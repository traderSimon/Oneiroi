"""One ephemeral Codex turn. Only public assistant text and bounded activity reach the chat."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
from threading import Condition, Event, Thread
import time
from uuid import uuid4

import agents
import branch_cli
import branches
from pm_cli import stop_child
import profiles
from roster import ACTIVE


class Unavailable(Exception):
    """Negotiation failed before sending any project content. A single exec is still safe."""


class LiveReply:
    """One writer and zero or more reattaching readers. No token queue or partial chat history."""

    def __init__(self, peer):
        self.peer = peer
        self.signal = Condition()
        self.seq = 0
        self.stage = "正在读取项目进度"
        self.text = ""
        self.done = False

    def update(self, stage, text=""):
        with self.signal:
            if not self.done and (stage, text) != (self.stage, self.text):
                self.stage, self.text = stage, text
                self.seq += 1
                self.signal.notify_all()

    def finish(self):
        with self.signal:
            self.done = True
            self.text = ""
            self.signal.notify_all()

    def read(self, since, wait=12):
        with self.signal:
            self.signal.wait_for(lambda: self.done or self.seq != since, wait)
            return dict(done=self.done, seq=self.seq, stage=self.stage, text=self.text)


class PublicText:
    """Do not relay reasoning, tool output, JSON-RPC errors or command lines."""

    def __init__(self, live):
        self.live = live
        self.active = None
        self.partial = ""
        self.answer = ""

    def handle(self, method, params):
        item = params.get("item", {})
        kind = item.get("type")
        if method == "item/started":
            if kind == "commandExecution":
                self.live.update("正在检查仓库副本")
            if kind == "agentMessage" and item.get("phase") in ("final_answer", None) and item.get("id"):
                self.active = item["id"]
                self.answer = ""
                self.partial = ""
        elif method == "item/agentMessage/delta" and self.active and params.get("itemId") == self.active:
            delta = params.get("delta")
            if isinstance(delta, str):
                self.partial = (self.partial + delta)[:4000]
                self.live.update("正在回复", self.partial)
        elif method == "item/completed" and kind == "agentMessage":
            if item.get("phase") == "commentary":
                self.live.update("工作进展", (item.get("text") or "")[:600])
            elif self.active and item.get("id") == self.active and item.get("phase") in ("final_answer", None):
                self.active = None
                self.answer = (item.get("text") or "").strip()
                self.live.update("正在保存", self.answer[:4000])


def disabled_servers():
    config = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser() / "config.toml"
    if not config.exists():
        return {}
    try:
        import tomllib
        with config.open("rb") as f:
            return {name: {"enabled": False} for name in tomllib.load(f).get("mcp_servers", {})}
    except (ImportError, ValueError, OSError, TypeError):
        raise Unavailable from None


def isolation(space, scratch, name):
    fs = {":minimal": "read"}
    extra = {}
    if space:
        fs = branch_cli.filesystem(space, scratch, False)
        fs[str(scratch)] = "read"
        extra["shell_environment_policy"] = {"inherit": "none", "set": branch_cli.runtime(scratch)}
    return dict(
        default_permissions=name,
        permissions={name: {"filesystem": fs, "network": {"enabled": False}}},
        allow_login_shell=False, web_search="disabled", project_doc_max_bytes=0,
        mcp_servers=disabled_servers(), developer_instructions="",
        **extra,
    )


def events(proc, stop, seconds):
    channel = queue.Queue(maxsize=128)
    closed = Event()

    def put(packet):
        while not closed.is_set():
            try:
                channel.put(packet, timeout=.2)
                return
            except queue.Full:
                pass

    def read():
        try:
            while not closed.is_set():
                raw = proc.stdout.readline(2_000_001)
                if not raw or len(raw) > 2_000_000:
                    break
                packet = json.loads(raw)
                if not isinstance(packet, dict):
                    break
                put(packet)
        except (ValueError, OSError, RecursionError):
            pass
        finally:
            put(None)

    reader = Thread(target=read, daemon=True)
    reader.start()
    start = time.monotonic()
    try:
        while not stop.is_set():
            if seconds and time.monotonic() - start > seconds:
                raise agents.AgentError("等待模型超时，已保留问题，可以重新提问。")
            try:
                packet = channel.get(timeout=.2)
            except queue.Empty:
                continue
            if packet is None:
                return
            yield packet
        raise agents.AgentError("已停止本次答复")
    finally:
        closed.set()
        stop_child(proc)
        reader.join(timeout=1)


def safe_thread(res, name):
    return (
        res.get("approvalPolicy") == "never"
        and res.get("sandbox", {}).get("type") == "readOnly"
        and res.get("sandbox", {}).get("networkAccess") is False
        and res.get("thread", {}).get("ephemeral") is True
        and res.get("thread", {}).get("id")
        and (res.get("activePermissionProfile") or {}).get("id") == name
        and not res.get("instructionSources")
    )


def conversation(proc, settings, cwd, config, prompt, live, stop):
    def send(key, method, **params):
        msg = {"method": method, "params": params}
        if key is not None:
            msg["id"] = key
        proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())
        proc.stdin.flush()

    output = PublicText(live)
    thread = None
    started = False
    timeout = profiles.timeout(settings, agents.TIMEOUT)
    source = events(proc, stop, timeout)
    server_ready = False
    try:
        send(1, "initialize", clientInfo=dict(name="oneiroi", title="Oneiroi", version="0.7.0"),
             capabilities=dict(experimentalApi=True))
        for packet in source:
            key = packet.get("id")
            method = packet.get("method")
            params = packet.get("params") or {}
            result = packet.get("result") or {}
            if not started and (packet.get("error") or method == "error"):
                raise Unavailable
            if method == "mcpServer/startupStatus/updated" and params.get("status") in ("starting", "ready"):
                raise Unavailable
            if key is not None and method:
                raise agents.AgentError("当前对话不能执行需要额外权限的操作。")
            if key == 1 and not server_ready:
                server_ready = True
                send(None, "initialized")
                send(2, "thread/start", model=settings["model"] or None, cwd=str(cwd),
                     ephemeral=True, approvalPolicy="never", config=config,
                     baseInstructions="你是 Oneiroi 项目团队的一员。只做只读问答。禁止联网和修改任何文件。")
            elif key == 2 and server_ready and not thread:
                if not safe_thread(result, config["default_permissions"]):
                    raise Unavailable
                thread = result["thread"]["id"]
                send(3, "mcpServerStatus/list", threadId=thread)
            elif key == 3 and thread and not started:
                if result.get("nextCursor") or "data" not in result or any(
                    s.get("runtimeStatus") != "disabled" or s.get("tools") for s in result["data"]
                ):
                    raise Unavailable
                if stop.is_set():
                    raise agents.AgentError("已停止本次答复")
                started = True
                live.update("已连接，等待回复")
                send(4, "turn/start", threadId=thread, input=[dict(type="text", text=prompt)],
                     effort=settings["effort"])
            elif started:
                if params.get("threadId", thread) != thread:
                    continue
                if packet.get("error") or (method == "error" and not params.get("willRetry")):
                    raise agents._failure("codex", subprocess.CompletedProcess([], 1, json.dumps(packet), ""))
                if method == "error":
                    live.update("连接中断，正在重连")
                elif method == "turn/completed":
                    turn = params.get("turn", {})
                    if turn.get("status") != "completed" or not output.answer:
                        raise agents._failure("codex", subprocess.CompletedProcess([], 1, json.dumps(turn.get("error")), ""))
                    return {"answer": output.answer}
                else:
                    output.handle(method, params)
    except (OSError, KeyError, TypeError, AttributeError):
        pass
    finally:
        source.close()
        stop_child(proc)
    if started:
        raise agents.AgentError("回复中断，未保存不完整的答复。可重新提问。")
    raise Unavailable


def reply(role, body, context, instruction, live, cancel):
    project = ACTIVE.get()
    settings = profiles.normalize(profiles.profile(project, role), role == "pm")
    exe = agents._executable("codex")
    space = branches.CURRENT.get()
    if not exe or (space and (space.project != project["id"] or not project["autonomy"].get("branches"))):
        raise agents.AgentError("无法使用当前模型或仓库授权已变化。")
    prompt = agents.identity_brief(role) + instruction
    if space:
        prompt += branch_cli.instructions(space, False)
    else:
        prompt += "不得调用其他工具、读取文件或执行命令。"
    prompt += "请直接用中文回复，说明依据与下一步。不要返回 JSON、内部推理或原始日志。最多 3000 字。\n"
    prompt += json.dumps(dict(问题=body, 项目上下文=context), ensure_ascii=False)
    live.update("正在连接 Codex")
    base = agents._command("codex", exe, settings, repository=bool(space))
    cmd = [exe, "app-server", "--stdio", "--disable", "goals", *base[base.index("-c"):-1]]
    with tempfile.TemporaryDirectory(prefix="oneiroi-chat-") as tmp:
        scratch = Path(tmp).resolve()
        config = isolation(space, scratch, "chat_" + uuid4().hex)
        cwd = space.code if space else scratch
        with subprocess.Popen(cmd, cwd=scratch, env=agents._environment("codex"), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              start_new_session=os.name == "posix") as proc:
            return conversation(proc, settings, cwd, config, prompt, live, cancel)
