"""One Claude Code session, in a folder the user chose, driven by voice."""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from voice import VoiceError, split_reply

FREE_TOOLS = {"Read", "Glob", "Grep"}  # everything else waits for a click
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit"}
INSTRUCTIONS = (
    "The user is talking to you by voice through a small desk speaker, and their words come from speech "
    "recognition, so expect misheard names and ask when a request is ambiguous. "
    "End every final reply with one last line that starts with SPOKEN: followed by one or two short plain "
    "sentences that will be read aloud, with no markdown, code, file paths or symbols. "
    "Do not use AskUserQuestion; ask in your reply instead."
)
MISSING = "Claude Code isn't installed on this PC. Install it from claude.com/claude-code, then try again."
NPM = ("Your Claude Code was installed with npm, which can't run voice sessions on Windows. "
       "Install the native version from claude.com/claude-code, then try again.")


def find_claude():
    """Path of a Claude Code executable that can be started without cmd.exe."""
    found = shutil.which("claude.exe" if sys.platform == "win32" else "claude")
    if found:
        return found
    native = Path.home() / ".local/bin/claude.exe"
    if native.exists():
        return str(native)
    shim = shutil.which("claude")
    if shim:
        packaged = Path(shim).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        if packaged.exists():
            return str(packaged)
        raise VoiceError(NPM)
    raise VoiceError(MISSING)


def describe(tool, data):
    """(headline, everything the action would do) for the approval card."""
    if tool in ("Bash", "PowerShell"):
        return "Run a command", str(data.get("command", ""))
    path = str(data.get("file_path") or data.get("notebook_path") or "")
    if tool == "Write":
        return f"Write {path}", str(data.get("content", ""))
    if tool == "Edit":
        every = "Every match:\n" if data.get("replace_all") else ""
        return f"Edit {path}", f"{every}- {data.get('old_string', '')}\n+ {data.get('new_string', '')}"
    if tool == "WebFetch":
        return "Open a web page", str(data.get("url", ""))
    if tool == "WebSearch":
        return "Search the web", str(data.get("query", ""))
    return f"Use {tool}" + (f" on {path}" if path else ""), json.dumps(data, indent=2, ensure_ascii=False)


def routine_edit(folder, tool, data):
    """Whether "Allow all edits" covers this: a change to an ordinary file inside the project folder.
    Names starting with a dot are left out, because .claude, .git and the like can make programs run."""
    path = data.get("file_path") or data.get("notebook_path")
    if tool not in EDIT_TOOLS or not folder or not path:
        return False
    try:
        top = Path(folder).resolve()
        parts = (top / str(path)).resolve().relative_to(top).parts  # also follows links
    except (OSError, ValueError):
        return False
    return bool(parts) and not any(p.startswith(".") or ":" in p for p in parts)


ALOUD = {"Bash": "run a command", "PowerShell": "run a command", "Write": "write a file", "Edit": "edit a file",
         "NotebookEdit": "edit a notebook",
         "WebFetch": "open a web page", "WebSearch": "search the web"}


def aloud(tool):
    """What the action is, in words that can be spoken; the card has the details."""
    return ALOUD.get(tool, "use a tool")


def _hide_consoles():
    """Without this, starting claude.exe from a windowed app flashes a console window."""
    if sys.platform != "win32":
        return
    import subprocess
    import anyio
    original = anyio.open_process
    if getattr(original, "hides_console", False):
        return

    async def open_process(*args, **kwargs):
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        return await original(*args, **kwargs)
    open_process.hides_console = True
    anyio.open_process = open_process


class Session:
    def __init__(self, ask, model=None):
        self.ask = ask  # async (tool, input) -> bool
        self.model = model
        self._client = None
        self._folder = None
        self._connecting = asyncio.Lock()  # warm() and send() must not start two

    async def _gate(self, data, _id, _context):
        """Runs before every tool, whatever the settings files allow."""
        tool = data["tool_name"]
        if tool in FREE_TOOLS:
            return {}  # Claude Code's own rules still apply, e.g. files outside the folder
        approved = await self.ask(tool, data["tool_input"])
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if approved else "deny",
            "permissionDecisionReason": "Approved in the dashboard." if approved else "The user said no.",
        }}

    async def _permission(self, tool, data, _context):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
        if await self.ask(tool, data):
            return PermissionResultAllow()
        return PermissionResultDeny(message="The user said no.")

    async def warm(self, folder):
        """Start Claude Code ahead of the first question. Sends nothing, so it uses nothing."""
        if folder and os.path.isdir(folder):
            await self._connect(folder)

    async def _connect(self, folder):
        async with self._connecting:
            await self._start(folder)

    async def _start(self, folder):
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher
        if self._client and self._folder == folder:
            return
        await self.close()
        _hide_consoles()
        client = ClaudeSDKClient(ClaudeAgentOptions(
            cli_path=find_claude(), cwd=folder, model=self.model, permission_mode="default",
            # not "user": personal plugins and agents can take over the reply
            setting_sources=["project", "local"], strict_mcp_config=True,
            system_prompt={"type": "preset", "preset": "claude_code", "append": INSTRUCTIONS},
            hooks={"PreToolUse": [HookMatcher(hooks=[self._gate], timeout=3600, on_failure="block")]},
            can_use_tool=self._permission,
            env={"DITOO_TRAY_QUIET": "1"},  # our own hooks must not fight over the buddy
        ))
        await client.connect()
        self._client, self._folder = client, folder

    async def send(self, folder, text):
        """Say `text` to Claude; returns (what to show, what to say)."""
        from claude_agent_sdk import ClaudeSDKError, ResultMessage
        if not folder or not os.path.isdir(folder):
            raise VoiceError("Choose the project folder Claude should work in.")
        try:
            await self._connect(folder)
            await self._client.query(text)
            result = None
            async for message in self._client.receive_response():
                if isinstance(message, ResultMessage):
                    result = message
        except ClaudeSDKError as e:
            await self.close()
            raise VoiceError(f"Claude Code stopped unexpectedly: {str(e)[:200]}") from e
        if result is None:
            await self.close()
            raise VoiceError("Claude Code closed before answering. Try again.")
        answer = result.result or ""
        if result.is_error:
            if "login" in answer.lower() or "authenticat" in answer.lower():
                raise VoiceError("Claude Code isn't signed in. Open a terminal, run claude, and sign in.")
            raise VoiceError(f"Claude couldn't finish: {answer[:200] or result.subtype}")
        return split_reply(answer or "Done.")

    async def interrupt(self):
        if self._client:
            await self._client.interrupt()

    async def close(self):
        client, self._client, self._folder = self._client, None, None
        if client:
            await client.disconnect()
