"""Exercise the core user guides in both languages using an installed distribution."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess


REPO = Path(__file__).resolve().parents[1]


def guide_section(path, heading):
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading) + 1
    level = len(heading.split(" ", 1)[0])
    end = next((i for i in range(start, len(lines)) if re.match(rf"^#{{1,{level}}} ", lines[i])), len(lines))
    return "\n".join(lines[start:end])


def blocks(section, language):
    return re.findall(rf"^```{language}\n(.*?)\n```$", section, re.MULTILINE | re.DOTALL)


def check_output_argument(args, expected):
    """A guide being tested may write only its designated file in the temporary project."""
    outputs = []
    for index, arg in enumerate(args):
        flag, equals, value = arg.partition("=")
        if flag.startswith("--") and len(flag) > 2 and "--output".startswith(flag):
            if not equals:
                value = args[index + 1] if index + 1 < len(args) else None
            outputs.append(value)
    if outputs != [expected]:
        raise ValueError(f"The documented command must write to {expected}")


def config_arguments(block, *, windows, python, server):
    """Resolve only the two documented shell expressions. Run the CLI without a shell."""
    lines = block.splitlines()
    if windows:
        if lines[:-1] != [
            "$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source",
            "$server = (Resolve-Path examples/local_tools.py).Path",
        ]:
            raise ValueError("The PowerShell example must resolve the installed interpreter and example server")
        upstream = "$python -I -X utf8 $server"
    else:
        if len(lines) != 1:
            raise ValueError("Expected one POSIX client config command")
        upstream = '"$(command -v python)" -I -X utf8 "$PWD/examples/local_tools.py"'
    local, separator, tail = lines[-1].partition(" -- ")
    if not separator or tail != upstream:
        raise ValueError("Check the upstream executable, arguments and path quoting in the client config example")
    return [*shlex.split(local), "--", python, "-I", "-X", "utf8", server]


def check_core_guides(python, proxy, checker, work, env, language):
    """Copy the documented example data outside the repository and run the selected translation."""
    if work.resolve().is_relative_to(REPO):
        raise ValueError("Run the installed guide checks outside the source tree")
    chinese = language == "zh"
    suffix = "_zh" if chinese else ""
    examples = work / "examples"
    for name in ("quickstart.py", "local_tools.py", "catalog.json", "policy.json", "readonly.json", "readonly/hello.txt",
                 "workspace/sample.txt"):
        dest = examples / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "examples" / name, dest)

    def run(args, *, input_text=None, code=0):
        result = subprocess.run(args, cwd=work, env=env, input=input_text, capture_output=True,
                                encoding="utf-8", timeout=45, check=False)
        if result.returncode != code:
            raise ValueError(f"{language} guide: expected exit {code}, got {result.returncode}: {result.stderr}")
        return result.stdout

    readme = REPO / f"README{suffix}.md"
    start = guide_section(readme, "## 跑通第一次读取" if chinese else "## Read your first file")
    shell = "powershell" if os.name == "nt" else "sh"
    executable = r".\.venv\Scripts\python.exe" if os.name == "nt" else ".venv/bin/python"
    block, = blocks(start, shell)
    commands = [line.split(maxsplit=1) for line in block.splitlines() if "examples/quickstart.py" in line]
    if len(commands) != 2 or any(first != executable for first, tail in commands):
        raise ValueError(f"{readme.name} must use its virtual environment for both quickstart commands")
    read, config = (shlex.split(tail) for first, tail in commands)
    flags = ["--lang", "zh"] if chinese else []
    if read != ["-I", "examples/quickstart.py", *flags] or config != [*read, "--config"]:
        raise ValueError(f"Unexpected quickstart command in {readme.name}")
    if run([python, *read]).strip() != "PASS  read_file(hello.txt) -> Hello from Agent Immunity!":
        raise ValueError(f"{readme.name} did not read the sample file")
    fragment = json.loads(run([python, *config]))
    if Path(fragment["command"]) != python.absolute() or Path(fragment["args"][-1]) != examples / "local_tools.py":
        raise ValueError(f"{readme.name} produced a configuration for a different install or server")
    def operator(args, **kwargs):
        program, *args = shlex.split(args) if isinstance(args, str) else args
        prefix = args[:2] if args[:1] == ["--lang"] else []
        if prefix != flags:
            raise ValueError(f"Expected the {language} CLI in the {program} example")
        binary = {"agent-immunity": proxy, "agent-immunity-check": checker}[program]
        if program == "agent-immunity" and args[len(flags):len(flags) + 1] not in (["init"], ["config"], ["explain"]):
            raise ValueError(f"Unexpected operator command in the {language} guide")
        return run([binary, *args], **kwargs)

    upgrade = guide_section(readme, "## 升级前检查" if chinese else "## Check an upgrade")
    compare, = blocks(upgrade, "sh")
    review = json.loads(operator(compare, code=2))
    if review["status"] != "review" or {item["code"] for item in review["findings"]} != {
            "POLICY_FILE_ROOTS_EXPANDED", "POLICY_TOOL_ADDED"}:
        raise ValueError(f"{readme.name} did not show the policy changes")

    integration = REPO / "docs" / f"mcp_integration{suffix}.md"
    section = guide_section(integration, "### 从已授权的策略生成客户端配置" if chinese else
                            "### Generate a client configuration from an approved policy")
    block, = blocks(section, shell)
    args = config_arguments(block, windows=os.name == "nt", python=python, server=examples / "local_tools.py")
    if fragment != json.loads(operator(args)):
        raise ValueError(f"{readme.name} and {integration.name} produced different client entries")

    doctor = REPO / "docs" / f"doctor{suffix}.md"
    lookup = guide_section(doctor, "## 查询指定工具为何不可见" if chinese else "## Find out why a tool is missing")
    command, = blocks(lookup, "sh")
    visibility = json.loads(operator(command))
    if (visibility["status"], visibility["tool_visibility"]) != ("pass", "visible"):
        raise ValueError(f"{doctor.name} did not identify the authorized reader")

    guide = REPO / "docs" / f"init{suffix}.md"
    manual = guide_section(guide, "## 只开放示例中的文件读取" if chinese else "## Authorize the sample file reader")
    create, check = blocks(manual, "sh")
    draft = examples / "draft.json"
    create_args = shlex.split(create)
    check_output_argument(create_args, "examples/draft.json")
    operator(create_args)
    tools = json.loads(draft.read_bytes())["tools"]
    if set(tools) != {"read_file"} or tools["read_file"]["capabilities"] != []:
        raise ValueError(f"{guide.name} did not create an unprivileged read_file draft")
    initial = json.loads(operator(check, code=1))
    if initial["status"] != "error" or "POLICY_INVALID" not in {f["code"] for f in initial["findings"]}:
        raise ValueError(f"{guide.name} did not diagnose the missing capability grant")
    policy_block, = blocks(manual, "json")
    policy = json.loads(policy_block)
    draft.write_text(policy_block, encoding="utf-8")

    interactive = guide_section(guide, "## 交互式生成同一份只读策略" if chinese else "## Create the same policy interactively")
    create_interactive, check_interactive = blocks(interactive, "sh")
    answers, = blocks(interactive, "text")
    interactive_args = shlex.split(create_interactive)
    check_output_argument(interactive_args, "examples/interactive-read.json")
    transcript = operator(interactive_args, input_text=answers + "\n")
    if ("确认保存请输入 YES" if chinese else "Type YES") not in transcript:
        raise ValueError(f"{guide.name} did not prompt for confirmation in the documented language")
    if json.loads((examples / "interactive-read.json").read_bytes()) != policy:
        raise ValueError(f"{guide.name} granted different permissions in manual and interactive setup")
    for command in (check, check_interactive):
        report = json.loads(operator(command))
        if (report["status"], report["registered_tools"], report["hidden_tools"]) != ("pass", 1, 2):
            raise ValueError(f"{guide.name} did not authorize exactly the sample reader")

    troubleshooting = REPO / "docs" / f"troubleshooting{suffix}.md"
    lookup = guide_section(troubleshooting, "## 按错误码查询" if chinese else "## Look up an error code")
    commands, = blocks(lookup, "sh")
    if not {"UPSTREAM_NOT_FOUND", "ARGUMENTS_DENIED", "-32001"} <= {line.split()[-1] for line in commands.splitlines()}:
        raise ValueError(f"{troubleshooting.name} is missing a documented diagnostic")
    for command in commands.splitlines():
        output = operator(command)
        if command.split()[-1] not in output or bool(re.search(r"[\u3400-\u9fff]", output)) != chinese:
            raise ValueError(f"{troubleshooting.name} returned an unexpected code or language")
    print(f"Installed {language} core guides passed: sample read, client config, authorization, checks and explain.")
