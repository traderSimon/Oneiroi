"""Isolated Git checkouts. Publish only new local refs after matching a live assignment."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from board import check
from roster import valid_id

CURRENT = ContextVar("oneiroi_checkout", default=None)
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
LIMIT = 16 * 1024 * 1024
DENIED = re.compile(
    r"(^|/)(?:\.git|\.codex|\.agents|\.ssh|\.aws|\.env(?:\..*)?|\.netrc|"
    r"\.npmrc|\.pypirc|.*\.(?:key|p12|pfx|pem)|id_[a-z0-9]+)(?:/|$)",
    re.I,
)


def branch_name(project, actor, topic, task, attempt):
    check(
        re.fullmatch(r"p-[0-9a-f]{10}|demo", project)
        and valid_id(actor)
        and re.fullmatch(r"T-\d+", topic)
        and re.fullmatch(r"v\d+-\d+", task)
        and re.fullmatch(r"[0-9a-f]{32}", attempt),
        "分支身份或任务编号无效",
    )
    return f"oneiroi/{project}/{actor}/{topic.lower()}-{task}-{attempt[:10]}"


def repositories(project):
    check(
        project["autonomy"].get("branches") and project.get("repositories"),
        "请在「模型与权限」确认 Git 分支开发范围",
    )
    return [Repository(repo, n) for n, repo in enumerate(project["repositories"], 1)]


def predecessors(topic, task):
    rows = {}
    # Start from the employee's previous submission. It may already integrate all dependencies.
    for prior in [task, *(topic["tasks"][n - 1] for n in task.get("after", []))]:
        if prior is not task:
            check(prior["done"], "前置任务尚未交付")
        for attempt in reversed(prior.get("attempts", [])):
            git_data = attempt.get("git", {})
            commits = git_data.get("commits", [])
            written = {row["repoId"] for row in commits}
            tips = commits + [p for p in git_data.get("parents", []) if p["repoId"] not in written]
            if tips:
                for row in tips:
                    rows[row["commit"], row["repoId"]] = row
                break
    return list(rows.values())


def git_env():
    env = {
        k: os.environ[k]
        for k in ("PATH", "SYSTEMROOT", "USERPROFILE", "HOME", "TMPDIR", "TEMP", "TMP")
        if k in os.environ
    }
    return dict(
        env,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_LFS_SKIP_SMUDGE="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="file",
        LC_ALL="C",
        LANG="C",
    )


def git(
    root, *args, data=None, output=None, identity="team", message="Git 操作未完成，请检查本机仓库和 Git 权限"
):
    command = [
        "git",
        "--no-pager",
        "--literal-pathspecs",
        "-c",
        "core.hooksPath=" + os.devnull,
        "-c",
        "core.fsmonitor=false",
        "-c",
        "protocol.allow=never",
        "-c",
        "protocol.file.allow=always",
        "-c",
        "submodule.recurse=false",
        "-c",
        "gc.auto=0",
        "-c",
        "maintenance.auto=false",
        "-c",
        "user.name=Oneiroi " + identity,
        "-c",
        f"user.email={identity}@oneiroi.invalid",
        "-c",
        "commit.gpgsign=false",
        *args,
    ]
    try:
        with ExitStack() as stack:
            stdin = stack.enter_context(data.open("rb")) if isinstance(data, Path) else None
            stdout = stack.enter_context(output.open("xb")) if output else subprocess.PIPE
            result = subprocess.run(
                command,
                cwd=root,
                env=git_env(),
                stdin=stdin,
                input=None if stdin else data or b"",
                stdout=stdout,
                stderr=subprocess.PIPE,
                timeout=90,
                shell=False,
            )
    except subprocess.TimeoutExpired:
        raise ValueError("Git 操作超时，检查仓库大小和本地对象是否齐全") from None
    except OSError:
        raise ValueError(message) from None
    check(result.returncode == 0, message)
    return result.stdout or b""


def oid(root, rev="HEAD"):
    value = (
        git(
            root,
            "rev-parse",
            "--verify",
            rev + "^{commit}",
            message="仓库没有可读的提交，请先在本机创建或拉取一次提交",
        )
        .decode()
        .strip()
    )
    check(OID.fullmatch(value), "无法核对提交号")
    return value


def reference(root):
    name = git(root, "rev-parse", "--symbolic-full-name", "HEAD").decode("utf-8", "replace").strip()
    return dict(current=name.removeprefix("refs/heads/"), base=oid(root))


class Repository:
    def __init__(self, repo, index):
        self.source = Path(repo["path"])
        self.key = f"r{index}"
        self.name = repo["name"]
        self.check_root()
        self.identity = self.source.stat(), (self.source / ".git").stat()
        ref = reference(self.source)
        self.base = ref["base"]
        self.current = ref["current"]
        self.id = sha256(os.fsencode(self.source)).hexdigest()[:20]
        self.skipped = {
            e[2:] for e in git(self.source, "ls-files", "-t", "-z").split(b"\0") if e.startswith(b"S ")
        }

    def check_root(self):
        check(
            self.source.is_absolute()
            and self.source.resolve(strict=True) == self.source
            and not (self.source / ".git").is_symlink()
            and (self.source / ".git").exists(),
            "关联仓库已移动或目录已变化，请重新关联",
        )
        root = os.fsdecode(git(self.source, "rev-parse", "--show-toplevel").rstrip(b"\n"))
        check(Path(root).resolve() == self.source, "关联目录不再是原仓库根目录")
        if hasattr(self, "identity"):
            check(
                all(
                    os.path.samestat(info, path.stat())
                    for info, path in zip(self.identity, (self.source, self.source / ".git"), strict=True)
                ),
                "关联仓库已替换，停止交付",
            )

    def describe(self):
        return dict(
            repository=self.name, key=self.key, repoId=self.id, base=self.base, sparse=bool(self.skipped)
        )

    def seed(self, folder, metadata):
        if not self.skipped:
            git(
                folder,
                "fetch",
                "-q",
                "--no-recurse-submodules",
                "--depth=1",
                "--no-tags",
                str(self.source),
                self.base,
                message=self.name + " · 无法读取本机提交，请先补齐本地对象",
            )
            (metadata / "FETCH_HEAD").unlink(missing_ok=True)
            return
        gitdir = Path(os.fsdecode(git(self.source, "rev-parse", "--absolute-git-dir").rstrip(b"\n")))
        rules = gitdir / "info" / "sparse-checkout"
        check(
            rules.is_file() and rules.resolve() == rules and rules.stat().st_size <= 2_000_000,
            "稀疏检出规则不可用，无法安全确定可读文件范围",
        )
        needed = {self.base.encode(), git(self.source, "rev-parse", self.base + "^{tree}").strip()}
        for entry in git(self.source, "ls-tree", "-r", "-t", "-z", self.base).split(b"\0"):
            if entry:
                fields, _, path = entry.partition(b"\t")
                _, kind, value = fields.split()
                if kind == b"tree" or kind == b"blob" and path not in self.skipped:
                    needed.add(value)
        pack = metadata.parent / (self.key + ".pack")
        git(
            self.source,
            "pack-objects",
            "--stdout",
            "-q",
            "--window=0",
            data=b"\n".join(needed) + b"\n",
            output=pack,
            message=self.name + " · 稀疏目录中缺少本机对象，请先补齐文件",
        )
        git(folder, "config", "core.repositoryformatversion", "1")
        git(folder, "config", "extensions.partialClone", "snapshot")
        git(folder, "config", "remote.snapshot.promisor", "true")
        git(folder, "index-pack", "--stdin", "--promisor", data=pack)
        pack.unlink()
        (metadata / "shallow").write_text(self.base + "\n", encoding="ascii")
        git(folder, "config", "core.sparseCheckout", "true")
        (metadata / "info").mkdir(exist_ok=True)
        (metadata / "info" / "sparse-checkout").write_bytes(rules.read_bytes())

    def validate(self, evidence, project):
        branch = evidence["branch"]
        check(
            evidence.get("repoId") == self.id and evidence.get("base") == self.base,
            "前次交付与当前仓库或基线不同，请先核对版本，再重新分工",
        )
        check(
            re.fullmatch(
                r"oneiroi/" + re.escape(project) + r"/[a-z][a-z0-9_-]{0,30}/t-\d+-v\d+-\d+-[0-9a-f]{10}",
                branch,
            )
            and OID.fullmatch(evidence["commit"]),
            "无法识别该分支回执",
        )
        check(
            oid(self.source, "refs/heads/" + branch) == evidence["commit"],
            "交付分支已被移动，请复核提交后再执行",
        )


def changed_paths(root, *, base=None):
    revisions = [base, "HEAD"] if base else ["HEAD"]
    raw = git(
        root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", *revisions, "--"
    )
    return {os.fsdecode(s) for s in raw.split(b"\0") if s}


def validate_file(root, name):
    check(
        name
        and len(name) <= 1024
        and name.isprintable()
        and "\\" not in name
        and ":" not in name
        and all(s not in ("", ".", "..") for s in name.split("/"))
        and not DENIED.search(name),
        "包含越界路径、受保护的配置或敏感文件，已阻止提交",
    )
    path = root / name
    check(path.resolve() == path and not path.is_symlink(), "不自动提交符号链接")
    if path.exists():
        check(
            path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= LIMIT,
            "只允许提交普通文件，单个文件不能超过 16 MB",
        )


class Space:
    def __init__(self, directory, repos, project, branch="snapshot", role="pm"):
        self.root = Path(directory).resolve()
        self.code = self.root / "code"
        self.meta = self.root / "metadata"
        self.code.mkdir()
        self.meta.mkdir()
        self.repos = repos
        self.project = project
        self.branch = branch
        self.role = role
        self.starts = {}
        self.inherited = []

    def checkout(self, stop, parents=(), template=None):
        by_repo = {r.id: r for r in self.repos}
        check(all(p["repoId"] in by_repo for p in parents), "上次交付关联的仓库已移除，请先核对范围")
        for repo in self.repos:
            check(not stop.is_set(), "已停止准备 Git 分支")
            repo.check_root()
            folder = self.code / repo.key
            if template:
                self.copy_index(template, repo)
            else:
                options = ["--object-format=sha256"] if len(repo.base) == 64 else []
                git(
                    self.code,
                    "init",
                    "--quiet",
                    "--template=",
                    *options,
                    "--separate-git-dir=" + str(self.meta / repo.key),
                    str(folder),
                )
                repo.seed(folder, self.meta / repo.key)
            git(
                folder,
                "checkout",
                "-q",
                "-b",
                self.branch,
                repo.base,
                message=repo.name + " · 无法检出该版本，请检查仓库路径与磁盘空间",
            )
            for row in parents:
                if row["repoId"] == repo.id:
                    self.import_ref(repo, row)
                    git(
                        folder,
                        "merge",
                        "--no-edit",
                        "--no-stat",
                        row["commit"],
                        identity=self.role,
                        message=repo.name
                        + " · 同事的提交在临时目录中合并失败。请协调冲突后重新分工，原分支不变",
                    )
                    self.inherited.append(row)
            self.starts[repo.key] = oid(folder)
        return self

    def copy_index(self, source, repo):
        # All metadata here was created by this run. Only immutable temporary Git objects are shared.
        original = source.meta / repo.key
        target = self.meta / repo.key

        def copy(a, b):
            if Path(a).is_relative_to(original / "objects"):
                try:
                    os.link(a, b)
                    return
                except OSError:
                    pass
            shutil.copy2(a, b)

        shutil.copytree(original, target, copy_function=copy)
        folder = self.code / repo.key
        folder.mkdir()
        (folder / ".git").write_text("gitdir: " + target.as_posix() + "\n", encoding="utf-8")
        git(folder, "checkout-index", "-a", message="无法按提交还原代码副本")

    def import_ref(self, repo, row):
        repo.validate(row, self.project)
        folder = self.code / repo.key
        git(
            folder,
            "fetch",
            "-q",
            "--no-tags",
            "--no-recurse-submodules",
            str(repo.source),
            row["commit"] + ":refs/heads/" + row["branch"],
            message="无法载入同事分支，请核对本地记录",
        )
        (self.meta / repo.key / "FETCH_HEAD").unlink(missing_ok=True)

    def clean_copy(self, directory, stop):
        copy = Space(directory, self.repos, self.project, "verified", self.role)
        for repo in self.repos:
            check(not stop.is_set(), "已停止核验")
            folder = self.code / repo.key
            clean = copy.code / repo.key
            copy.copy_index(self, repo)
            copy.starts[repo.key] = oid(clean)
            check(copy.starts[repo.key] == oid(folder), "测试副本与提交不一致")
        return copy

    def describe(self):
        return [dict(r.describe(), start=self.starts[r.key]) for r in self.repos]

    def check_folder(self, repo):
        folder = self.code / repo.key
        pointer = folder / ".git"
        check(
            folder.resolve(strict=True) == folder
            and pointer.is_file()
            and not pointer.is_symlink()
            and pointer.stat().st_size < 8192,
            "执行目录或 Git 元数据已变化，停止交付",
        )
        value = pointer.read_text(encoding="utf-8").strip()
        check(
            value.startswith("gitdir: ") and Path(value[8:]) == self.meta / repo.key,
            "执行目录或 Git 元数据已变化，停止交付",
        )
        check(oid(folder) == self.starts[repo.key], "本地执行期间分支发生变化，停止交付")
        return folder

    def stage(self, files, topic, task):
        check(isinstance(files, list) and len(files) <= 240, "请列出本次提交的文件，最多 240 项")
        selected = {r.key: set() for r in self.repos}
        for name in files:
            check(isinstance(name, str), "交付文件路径无效")
            key, _, path = name.partition("/")
            check(key in selected and path, "交付文件需以指定的仓库目录开头，例如 r1/src/app.py")
            selected[key].add(path)
        commits = []
        for repo in self.repos:
            folder = self.check_folder(repo)
            names = selected[repo.key]
            check(changed_paths(folder) <= names, "有改动的受跟踪文件未列入交付清单，请核对后重试")
            if not names:
                # A real merge can be the only copy of the exact revision QA ran.
                # Keep it on a new ref. Fast-forwards are already reachable on a contributor's branch.
                start = self.starts[repo.key]
                inherited = {p["commit"] for p in self.inherited if p["repoId"] == repo.id}
                if task.get("kind") == "test" and start != repo.base and start not in inherited:
                    commits.append(
                        dict(
                            repo.describe(),
                            branch=self.branch,
                            start=repo.base,
                            task=task["id"],
                            commit=start,
                            files=sorted(changed_paths(folder, base=repo.base)),
                            integration=True,
                        )
                    )
                continue
            for name in names:
                validate_file(folder, name)
            git(
                folder,
                "add",
                "-A",
                "--",
                *sorted(names),
                message="无法暂存所列文件，请核对仓库、路径和忽略规则",
            )
            actual = changed_paths(folder)
            check(actual and actual <= names, "交付文件没有有效改动，未创建空分支")
            git(
                folder,
                "commit",
                "-qm",
                f"{self.role} · {topic} {task['id']} · {task['title'][:120]}",
                identity=self.role,
                message="无法在独立分支上创建提交",
            )
            commit = oid(folder)
            row = dict(
                repo.describe(),
                branch=self.branch,
                start=self.starts[repo.key],
                task=task["id"],
                commit=commit,
                files=sorted(actual),
            )
            commits.append(row)
        return commits

    def export(self, rows, stop):
        """Prepare objects without touching any branch, index, working file or FETCH_HEAD in the source."""
        for row in rows:
            check(not stop.is_set(), "已停止，未创建交付分支")
            repo = next(r for r in self.repos if r.id == row["repoId"])
            repo.check_root()
            folder = self.code / repo.key
            check(oid(folder) == row["commit"], "分支提交已经变化")
            pack = self.root / (repo.key + ".pack")
            spec = (row["commit"] + "\n^" + row["base"] + "\n").encode()
            git(folder, "pack-objects", "--revs", "--stdout", "-q", data=spec, output=pack)
            check(pack.stat().st_size <= 64 * 1024 * 1024, "本次提交超过 64 MB，请缩小范围")
            check(not stop.is_set(), "已停止，未创建交付分支")
            git(
                repo.source,
                "unpack-objects",
                "-q",
                "--strict",
                data=pack,
                message="写入 Git 对象失败，请检查空间和关联仓库权限",
            )
            check(oid(repo.source, row["commit"]) == row["commit"], "Git 对象核验失败")

    def publish(self, row):
        repo = next(r for r in self.repos if r.id == row["repoId"])
        repo.check_root()
        git(
            repo.source,
            "update-ref",
            "--no-deref",
            "refs/heads/" + self.branch,
            row["commit"],
            "0" * len(row["commit"]),
            message=repo.name + " · 分支名已占用或无写入权限，未覆盖已有分支",
        )


@contextmanager
def checkout(repos, project, stop, *, branch="snapshot", role="pm", parents=(), template=None):
    with tempfile.TemporaryDirectory(prefix="oneiroi-code-") as directory:
        work = Space(directory, repos, project, branch, role).checkout(stop, parents, template)
        token = CURRENT.set(work)
        try:
            yield work
        finally:
            CURRENT.reset(token)


def info(project):
    rows = []
    for index, item in enumerate(project.get("repositories", []), 1):
        try:
            repo = Repository(item, index)
            rows.append(dict(repo.describe(), path=str(repo.source), current=repo.current))
        except (ValueError, OSError) as exc:
            rows.append(
                dict(
                    repository=item["name"],
                    path=item["path"],
                    error=str(exc) if isinstance(exc, ValueError) else "仓库不可用，请重新关联",
                )
            )
    return rows


def diff(project, topics, data):
    item = next(
        (
            r
            for topic in topics
            for version in [topic, *topic["archive"]]
            for task in version["tasks"]
            for a in task.get("attempts", [])
            if a["id"] == data.get("attempt")
            for r in a.get("git", {}).get("commits", [])
            if r["repoId"] == data.get("repoId")
        ),
        None,
    )
    check(item, "未找到本团队的提交记录")
    repo = next(
        (
            r
            for r in project.get("repositories", [])
            if sha256(os.fsencode(r["path"])).hexdigest()[:20] == item["repoId"]
        ),
        None,
    )
    check(repo, "该仓库已移除，保留原有回执")
    root = Repository(repo, 1).source
    check(all(OID.fullmatch(item[k]) for k in ("start", "commit")), "提交记录不完整")
    with tempfile.TemporaryDirectory(prefix="oneiroi-diff-") as temp:
        output = Path(temp) / "diff"
        git(
            root,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            "--ignore-submodules=all",
            "--stat",
            "--patch",
            item["start"],
            item["commit"],
            "--",
            output=output,
            message="无法读取原提交。请确认本地 Git 历史是否仍可用",
        )
        with output.open("rb") as file:
            body = file.read(200001)
    return dict(text=body[:200000].decode("utf-8", "replace"), truncated=len(body) > 200000, **item)
