"""User-initiated Git imports. Remote URLs and authorization never enter a PM prompt."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from pathlib import Path
import os
import queue
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

import agents
import branches
from board import check
from pm_cli import Cancelled, stop_child
from projects import inspect_repo


def parse_remote(value):
    check(isinstance(value, str) and 0 < len(value.strip()) <= 1600, "请填写 Git 地址")
    value = value.strip()
    check(not re.search(r"[\x00-\x20\x7f\\?#%]", value), "地址不支持空格、参数、转义或凭据")
    if value.startswith("git@"):
        match = re.fullmatch(r"git@([A-Za-z0-9.-]+):(.+)", value)
        check(match, "SSH 地址格式应为 git@主机:组织/仓库.git")
        value = f"ssh://git@{match[1]}/{match[2]}"
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError:
        raise ValueError("Git 地址的主机或端口有误") from None
    ssh = u.scheme == "ssh"
    check(u.scheme in ("ssh", "https"), "请使用 HTTPS、ssh:// 或 git@ 地址")
    check(
        not u.password and ((ssh and u.username == "git") or (not ssh and u.username is None)),
        "请不要在链接中包含账号密码或令牌。SSH 用户名需为 git。",
    )
    host = (u.hostname or "").lower()
    check(
        re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]", host) and ".." not in host,
        "请输入有效的 Git 主机名",
    )
    check(port is None or 1 <= port <= 65535, "Git 端口超出范围")
    parts = u.path.removeprefix("/").rstrip("/").split("/")
    check(
        2 <= len(parts) <= 16
        and all(
            re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", p) and not p.endswith(".") for p in parts
        ),
        "请使用仓库根地址，路径应含组织名和仓库名",
    )
    github = host == "github.com" and (port is None or port == (22 if ssh else 443))
    check(not github or len(parts) == 2, "请使用 GitHub 仓库根地址，无需分支或文件路径")
    path = "/".join(parts)
    target = host + (f":{port}" if port else "")
    remote = f"{u.scheme}://{'git@' if ssh else ''}{target}/{path}"
    website = "https://" + (host if ssh else target) + "/" + path.removesuffix(".git")
    return dict(
        url=remote, page=website, github=github, ssh=ssh, name=parts[-1].removesuffix(".git"), host=host
    )


def gh_path():
    exe = "gh.exe" if os.name == "nt" else "gh"
    bundled = Path(__file__).resolve().parent / "vendor" / "gh" / exe
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    return shutil.which("gh")


def git_env():
    keys = (
        "HOME",
        "PATH",
        "USERPROFILE",
        "SYSTEMROOT",
        "LOCALAPPDATA",
        "APPDATA",
        "TEMP",
        "TMP",
        "TMPDIR",
        "XDG_CONFIG_HOME",
        "SSH_AUTH_SOCK",
        "GH_CONFIG_DIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    )
    env = {k: os.environ[k] for k in keys if k in os.environ}
    if not any(k.lower() in ("http_proxy", "https_proxy") for k in env):
        env.update(agents.SYSTEM_NETWORK)
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="never",
        SSH_ASKPASS_REQUIRE="never",
        LC_ALL="C",
        LANG="C",
        GIT_LFS_SKIP_SMUDGE="1",
        NO_COLOR="1",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
        GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=12 "
        "-o ConnectionAttempts=1 -o ClearAllForwardings=yes -o ForwardAgent=no",
    )
    return env


def device_code(line):
    found = re.search(r"one-time code(?:[: ]+|\s*\()([A-Z0-9]{4}-[A-Z0-9]{4})\b", line, re.I)
    return found[1].upper() if found else ""


def classify(detail):
    detail = detail.lower()
    if "remote branch" in detail and "not found" in detail:
        return "failed", "远端找不到指定分支。请核对大小写，移除此项后重新输入。"
    if "host key verification failed" in detail or "host identification has changed" in detail:
        return "host", "SSH 主机身份尚未确认或已变化。请在终端核对官方指纹，再重试。"
    if any(
        s in detail
        for s in (
            "permission denied",
            "authentication failed",
            "could not read username",
            "could not read password",
            "repository not found",
            "not authorized",
            "access denied",
            "returned error: 401",
            "returned error: 403",
            "returned error: 404",
            "could not read from remote repository",
        )
    ):
        return "auth", "无法读取仓库。请核对仓库地址和账号权限，私有仓库可能需要授权。"
    if "no space left" in detail:
        return "failed", "本机空间不足。请清理空间后重试。"
    if "certificate" in detail:
        return "failed", "HTTPS 证书验证失败。请先检查主机和证书。"
    return "failed", "拉取失败。请检查仓库地址、网络、代理或本机 Git。"


def pipe(command, cwd, cancel, timeout, on_line):
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=git_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=os.name == "posix",
        shell=False,
    ) as proc:
        channel = queue.Queue()

        def reader():
            try:
                with proc.stdout as stream:
                    pending = b""
                    while buf := stream.read1(8192):
                        parts = re.split(rb"[\r\n]", pending + buf)
                        pending = parts.pop()[-2048:]
                        for line in parts:
                            if line:
                                channel.put(line[-2048:])
                    if pending:
                        channel.put(pending)
            finally:
                channel.put(None)

        threading.Thread(target=reader, daemon=True).start()
        deadline = time.monotonic() + timeout
        try:
            while True:
                if cancel.is_set():
                    raise Cancelled()
                if time.monotonic() > deadline:
                    raise TimeoutError()
                try:
                    line = channel.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    return proc.wait(timeout=3)
                on_line(line.decode("utf-8", "replace"))
        finally:
            stop_child(proc)


def validate_branch(value):
    check(isinstance(value, str), "请填写 Git 分支名")
    value = value.strip()
    if not value:
        return ""
    check(len(value.encode("utf-8")) <= 240 and not value.startswith(("-", "refs/")) and
          value not in ("HEAD", "@") and value.isprintable(), "请填写短分支名，例如 feat/export")
    check(not re.search(r"[\s\\~^:?*\[\x7F]|\.\.|@\{", value) and not value.endswith(".") and
          all(s and not s.startswith(".") and not s.endswith(".lock") for s in value.split("/")),
          "分支名无效，请仅填写分支名，例如 feat/export")
    return value


def clone_command(remote, dest, gh=None):
    command = [
        "git",
        "-c",
        "credential.interactive=false",
        "-c",
        "protocol.allow=never",
        "-c",
        "protocol.https.allow=always",
        "-c",
        "protocol.ssh.allow=always",
        "-c",
        "core.hooksPath=" + os.devnull,
        "-c",
        "core.fsmonitor=false",
        "-c",
        "http.followRedirects=false",
        "-c",
        "fetch.fsckObjects=true",
    ]
    if gh:
        check(remote["github"] and not remote["ssh"], "仅 GitHub HTTPS 可使用 GitHub 登录")
        helper = "!" + shlex.quote(gh.replace("\\", "/")) + " auth git-credential"
        command.extend(("-c", "credential.helper=", "-c", f"credential.https://github.com.helper={helper}"))
    branch = validate_branch(remote.get("branch", ""))
    return [
        *command,
        "clone",
        "--no-local",
        "--depth=1",
        "--single-branch",
        "--no-tags",
        *([f"--branch={branch}"] if branch else []),
        "--no-recurse-submodules",
        "--progress",
        "--",
        remote["url"],
        str(dest),
    ]


class Imports:
    def __init__(self, home):
        self.root = Path(home) / "repositories"
        self.lock = threading.RLock()
        self.jobs = {}
        self.workers = {}
        self.pool = threading.BoundedSemaphore(3)

    def dispatch(self, data):
        check(data.get("actor") == "human", "仅项目负责人可以连接仓库")
        key, op = data.get("id"), data.get("op")
        check(isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key), "仓库请求 ID 无效")
        with self.lock:
            job = self.jobs.get(key)
            if op == "start" and not job:
                remote = parse_remote(data.get("url"))
                job = {
                    **remote,
                    "branch": validate_branch(data.get("branch", "")),
                    "id": key,
                    "state": "pending",
                    "message": "等待拉取",
                    "rev": 0,
                    "canLogin": remote["github"] and bool(gh_path()),
                    "code": "",
                    "local": "",
                }
                self.jobs[key] = job
                self.launch(job, "clone")
            elif not job:
                raise ValueError("连接已结束，请重新添加仓库")
            elif op in ("read", "start") or job["state"] == "ready":
                pass
            elif op == "cancel":
                if key in self.workers:
                    self.workers[key][0].set()
                self.update(job, "cancelled", "已停止导入")
            elif op in ("retry", "login", "watch", "https"):
                check(job["state"] in ("auth", "failed", "cancelled", "host"), "仓库请求仍在进行中")
                if op in ("login", "https"):
                    check(job["github"], "仅适用于 GitHub")
                if op == "login":
                    check(job["canLogin"], "请安装 GitHub CLI 后重试")
                    check(
                        not any(j["state"] in ("login", "device") for j in self.jobs.values()),
                        "已有登录请求，请先完成该次授权",
                    )
                if op in ("https", "login"):
                    job.update(url=job["page"] + ".git", ssh=False)
                self.launch(job, op)
            else:
                raise ValueError("无法识别仓库操作")
            return deepcopy(job)

    @staticmethod
    def update(job, state, message, **extra):
        job.update(state=state, message=message, code=extra.pop("code", ""), rev=job["rev"] + 1, **extra)

    def launch(self, job, op):
        cancel = threading.Event()
        key = job["id"]
        thread = threading.Thread(target=self.run, args=(key, op, cancel), daemon=True)
        self.workers[key] = (cancel, thread)
        self.update(
            job,
            "login" if op == "login" else "pending",
            "正在请求 GitHub 设备授权" if op == "login" else "等待拉取",
        )
        thread.start()

    def run(self, key, op, cancel):
        job = self.jobs[key]

        def live():
            if cancel.is_set() or self.workers.get(key, (None,))[0] is not cancel:
                raise Cancelled()

        def set_stage(state, message, **extra):
            with self.lock:
                live()
                self.update(job, state, message, **extra)

        def on_login(line):
            code = device_code(line)
            if code:
                set_stage("device", "在 GitHub 输入一次性验证码。确认后会自动继续。", code=code)

        try:
            with self.lock:
                live()
                remote = deepcopy(job)
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.root, prefix=".import-") as work:
                if op == "login":
                    command = [
                        gh_path(),
                        "auth",
                        "login",
                        "--web",
                        "--hostname",
                        "github.com",
                        "--git-protocol",
                        "https",
                        "--skip-ssh-key",
                        "--clipboard=false",
                    ]
                    if pipe(command, work, cancel, 930, on_login):
                        return set_stage("auth", "GitHub 登录未完成或已过期。可以重新授权。")
                    set_stage("pending", "GitHub 已确认登录，正在重新拉取")
                for attempt in range(20 if op == "watch" else 1):
                    if attempt:
                        set_stage("watching", f"等待仓库开通读取权限 · 已检查 {attempt} 次，15 秒后再试")
                        if cancel.wait(15):
                            raise Cancelled()
                    with self.pool:
                        live()
                        details = deque(maxlen=14)

                        def on_git(line, details=details):
                            details.append(line)
                            progress = re.match(
                                r"^(Receiving objects|Resolving deltas|Updating files):\s*(\d{1,3})%", line
                            )
                            if progress:
                                label = {
                                    "Receiving objects": "接收对象",
                                    "Resolving deltas": "整理差异",
                                    "Updating files": "检出文件",
                                }[progress[1]]
                                set_stage("cloning", label + " " + progress[2] + "%")

                        set_stage("cloning", "正在连接 " + remote["host"])
                        gh = gh_path() if remote["github"] and not remote["ssh"] else None
                        if gh and op != "login":
                            # Only ask the vendor helper for GitHub. Existing Git credentials work without gh.
                            if pipe(
                                [gh, "auth", "status", "--hostname", "github.com"],
                                work,
                                cancel,
                                20,
                                lambda _: None,
                            ):
                                gh = None
                        checkout = Path(work) / ("checkout-" + str(attempt))
                        status = pipe(clone_command(remote, checkout, gh), work, cancel, 480, on_git)
                        if not status:
                            inspect_repo(str(checkout))
                            ref = branches.reference(checkout)
                            if remote["branch"] and remote["branch"] != ref["current"]:
                                return set_stage("failed", "请确认填写的是远程分支名，不能用标签代替分支。")
                            target = self.root / key / remote["name"]
                            with self.lock:
                                live()
                                target.parent.mkdir(mode=0o700, exist_ok=True)
                                checkout.rename(target)
                                self.update(job, "ready", "仓库已拉取", local=str(target), **ref)
                            return
                    failure, explanation = classify("\n".join(details))
                    if failure != "auth" or op != "watch":
                        return set_stage(failure, explanation)
                set_stage("auth", "仍未获得读取权限。可请仓库管理员授权后重新尝试。")
        except Cancelled:
            pass
        except (TimeoutError, subprocess.TimeoutExpired):
            if not cancel.is_set():
                set_stage("failed", "等待授权或拉取超时。请检查登录和网络后重试。")
        except (OSError, ValueError, subprocess.SubprocessError):
            if not cancel.is_set():
                set_stage("failed", "请检查本机 Git、网络连接和仓库存储目录。")
        finally:
            with self.lock:
                if self.workers.get(key, (None,))[0] is cancel:
                    del self.workers[key]

    def close(self):
        with self.lock:
            active = list(self.workers.values())
            for cancel, _ in active:
                cancel.set()
        for _, worker in active:
            worker.join(timeout=3)
