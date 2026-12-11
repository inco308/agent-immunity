"""Install the wheel and sdist outside the source tree, check their entry points and write SHA256SUMS."""

import argparse
from email.parser import BytesHeaderParser
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile


REPO = Path(__file__).resolve().parents[1]
DATA = {"agent_immunity/dataset/cases.json", "agent_immunity/dataset/policy.json"}


def verify_metadata(raw, license_text, version):
    """Check the declared metadata and bundled license, including duplicate fields."""
    headers = BytesHeaderParser().parsebytes(raw)
    expected = {"Name": "agent-immunity", "Version": version,
                "License-Expression": "Apache-2.0", "License-File": "LICENSE",
                # The installation uses --no-deps. Check core and optional dependencies here.
                "Requires-Python": ">=3.10", "Provides-Extra": "interop",
                "Requires-Dist": 'mcp==1.30.0; extra == "interop"'}
    for field, value in expected.items():
        if headers.get_all(field) != [value]:
            raise ValueError(f"Expected exactly one {field} header with value {value}")
    if license_text.replace(b"\r\n", b"\n") != (REPO / "LICENSE").read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("The distribution LICENSE differs from the repository copy")


def verify_members(package, runtime):
    """Check archive members against the runtime, data and format-specific packaging files."""
    from agent_immunity import __version__ as version

    if package.name == f"agent_immunity-{version}-py3-none-any.whl":
        prefix = f"agent_immunity-{version}.dist-info/"
        with zipfile.ZipFile(package) as archive:
            files = set()
            for item in archive.infolist():
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError(f"Symlink in wheel: {item.filename}")
                if not item.is_dir():
                    if item.filename in files:
                        raise ValueError(f"Duplicate wheel member: {item.filename}")
                    files.add(item.filename)
            if not {prefix + "METADATA", prefix + "licenses/LICENSE"} <= files:
                raise ValueError("The wheel is missing METADATA or LICENSE")
            verify_metadata(archive.read(prefix + "METADATA"), archive.read(prefix + "licenses/LICENSE"), version)
        required = runtime | {prefix + tail for tail in ("WHEEL", "RECORD", "entry_points.txt")}
        allowed = required | {prefix + tail for tail in ("METADATA", "licenses/LICENSE", "top_level.txt")}
    elif package.name == f"agent_immunity-{version}.tar.gz":
        prefix = package.name.removesuffix(".tar.gz") + "/"
        with tarfile.open(package, "r:gz") as archive:
            files = set()
            for item in archive:
                if item.isdir():
                    continue
                if not item.isfile() or not item.name.startswith(prefix):
                    raise ValueError(f"Invalid sdist member type or root directory: {item.name}")
                name = item.name[len(prefix):]
                if name in files:
                    raise ValueError(f"Duplicate sdist member: {name}")
                files.add(name)
            if not {"PKG-INFO", "LICENSE"} <= files:
                raise ValueError("The sdist is missing PKG-INFO or LICENSE")
            with archive.extractfile(prefix + "PKG-INFO") as info, archive.extractfile(prefix + "LICENSE") as license_file:
                verify_metadata(info.read(), license_file.read(), version)
        required = runtime | {"README.md", "LICENSE", "pyproject.toml", "PKG-INFO"}
        # setuptools can include requires.txt when the project declares an optional dependency.
        metadata = {"PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt",
                    "top_level.txt", "requires.txt"}
        allowed = required | {"MANIFEST.in", "setup.cfg"} | {"agent_immunity.egg-info/" + part for part in metadata}
    else:
        raise ValueError(f"Unexpected distribution filename: {package.name}")
    missing, extra = required - files, files - allowed
    if missing or extra:
        raise ValueError(f"Unexpected contents of {package.name}: missing {sorted(missing)}, extra {sorted(extra)}")


def smoke_install(package, work, *, upgrade_interop=False):
    """Install one archive into its own fresh virtual environment outside the checkout."""
    from agent_immunity import __version__
    from scripts.check_installed_guides import check_core_guides
    from scripts.check_installed_upgrade import check_downstream_ci, check_live_upgrade

    work.mkdir()
    subprocess.run([sys.executable, "-I", "-m", "venv", "env"], cwd=work, check=True)
    windows = os.name == "nt"
    scripts = work / "env" / ("Scripts" if windows else "bin")
    python = scripts / ("python.exe" if windows else "python")
    env = {k: v for k, v in os.environ.items() if k.upper() not in {"PYTHONPATH", "PYTHONHOME"}}
    env["PYTHONUTF8"] = "1"

    def run(command, **options):
        return subprocess.run(command, cwd=work, env=env, check=True, timeout=180, **options)

    run([python, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-deps", package])
    run([python, "-I", "-c", ("import sys, agent_immunity; from pathlib import Path; "
          "assert agent_immunity.__version__ == sys.argv[1]; "
          "assert Path(agent_immunity.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())"), __version__])
    checker = scripts / ("agent-immunity-check.exe" if windows else "agent-immunity-check")
    proxy = scripts / ("agent-immunity.exe" if windows else "agent-immunity")
    run([checker, "--help"])
    run([python, "-I", "-X", "utf8", "-m", "agent_immunity.doctor", "--help"])
    run([python, "-I", "-X", "utf8", "-m", "agent_immunity.benchmark.run_evaluation", "--output", "benchmark.json", "--repeats", "2"])
    # Draft a policy from the saved catalog, grant the selected tool and check its contract.
    catalog = {"tools": [
        {"name": "get_time", "inputSchema": {
            "type": "object", "properties": {"timezone": {"type": "string"}, "seconds": {"type": "boolean"}},
            "required": ["timezone"], "additionalProperties": False}},
        {"name": "other", "inputSchema": {"type": "object"}},
    ]}
    (work / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    run([proxy, "init", "--catalog", "catalog.json", "--output", "draft.json", "--tool", "get_time"])
    draft = json.loads((work / "draft.json").read_text(encoding="utf-8"))
    tool = draft["tools"]["get_time"]
    if (set(draft["tools"]) != {"get_time"} or tool["capabilities"] != [] or tool["output_untrusted"] is not True
            or tool["parameters"] != {"timezone": "string", "seconds": "boolean"} or tool["required"] != ["timezone"]):
        raise ValueError(f"{package.name}: the draft changed the tool selection, permissions or input contract")
    tool["capabilities"] = ["compute"]
    run([proxy, "init", "--interactive", "--catalog", "catalog.json", "--output", "policy.json",
         "--tool", "get_time"], input=b".\ncompute\nYES\n")
    if json.loads((work / "policy.json").read_bytes()) != draft:
        raise ValueError(f"{package.name}: manual and interactive policies differ")
    checked = run([checker, "--policy", "policy.json", "--catalog", "catalog.json", "--tool", "get_time",
                   "--json"], stdout=subprocess.PIPE)
    report = json.loads(checked.stdout)
    if (report["status"] != "pass" or report["registered_tools"] != 1 or report["hidden_tools"] != 1
            or report["tool_visibility"] != "visible"):
        raise ValueError(f"{package.name}: the installed policy check failed")
    # Make an optional field required. The stricter candidate passes, but existing calls still need review.
    catalog["tools"][0]["inputSchema"]["required"].append("seconds")
    tool["required"].append("seconds")
    (work / "after.json").write_text(json.dumps(catalog), encoding="utf-8")
    (work / "candidate.json").write_text(json.dumps(draft), encoding="utf-8")
    drill = scripts / ("agent-immunity-drill.exe" if windows else "agent-immunity-drill")
    for language in ("en", "zh"):
        check_core_guides(python, proxy, checker, work / f"guides-{language}", env, language)
        check_downstream_ci(drill, work / f"downstream-{language}", env, language=language)
    result = subprocess.run([drill, "--policy", "policy.json", "--candidate-policy", "candidate.json",
                             "--old-catalog", "catalog.json", "--new-catalog", "after.json", "--json"],
                            cwd=work, env=env, timeout=30, stdout=subprocess.PIPE, check=False)
    comparison = json.loads(result.stdout)
    if (result.returncode != 2 or comparison["status"] != "review"
            or comparison["upgraded"]["status"] != "error" or comparison["candidate"]["status"] != "pass"):
        raise ValueError(f"{package.name}: unexpected outcome from the installed candidate policy drill")
    for prefix, warning in (([], "Do not retry automatically"), (["--lang", "zh"], "勿自动重试")):
        explained = run([proxy, *prefix, "explain", "-32001"], stdout=subprocess.PIPE)
        if warning not in explained.stdout.decode("utf-8"):
            raise ValueError(f"{package.name}: the installed timeout diagnostic omitted the retry warning")
    # Use an independent client and server to check the first denial, filtered environment and subsequent write.
    run([python, "-I", REPO / "scripts" / "check_installed_proxy.py", proxy])
    # Run the demo and check its exit code and summary.
    demo = subprocess.run([proxy, "demo"], cwd=work, env=env, stdout=subprocess.PIPE, timeout=180, check=False)
    if demo.returncode != 0 or b"PASS \xe2\x80\x94" not in demo.stdout:
        raise ValueError(f"{package.name}: demo failed with exit code {demo.returncode}")
    # Exercise both languages without relying on the calling shell's encoding.
    western = dict(env, PYTHONUTF8="0", PYTHONIOENCODING="cp1252")
    commands = [[proxy], [proxy, "proxy"], [proxy, "upgrade"], [checker], [drill]]
    for script in ("agent-immunity-demo", "agent-immunity-capture", "agent-immunity-probe"):
        commands.append([scripts / (script + ".exe" if windows else script)])
    for command in commands:
        for flags in ([], ["--lang", "zh"]):
            help_text = subprocess.run([*command, *flags, "--help"], cwd=work, env=western, check=True,
                                       stdout=subprocess.PIPE, timeout=30).stdout.decode("utf-8")
            has_chinese = any("\u4e00" <= char <= "\u9fff" for char in help_text)
            if "--help" not in help_text or "--lang" not in help_text or has_chinese != bool(flags):
                raise ValueError(f"{package.name}: incorrect operator language for {command[0].name}")
    if upgrade_interop:
        run([python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--require-hashes",
             "-r", REPO / "interop/requirements.lock"])
        check_live_upgrade(proxy, python, work / "live-upgrade", env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, help="directory containing the distribution archives")
    parser.add_argument("--upgrade-interop", action="store_true", help="install the pinned SDK in the wheel environment and test a live upgrade")
    args = parser.parse_args()
    directory = args.dist.resolve()
    wheels = sorted(directory.glob("agent_immunity-*.whl"))
    sources = sorted(directory.glob("agent_immunity-*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        parser.error("expected exactly one agent-immunity wheel and one sdist")
    packages = [wheels[0], sources[0]]
    sums = directory / "SHA256SUMS"
    if set(directory.iterdir()) - {*packages, sums}:
        parser.error("the directory contains files other than the distributions and their SHA256SUMS")
    runtime = {path.relative_to(REPO).as_posix() for path in (REPO / "agent_immunity").rglob("*.py")} | DATA
    for package in packages:
        verify_members(package, runtime)
    expected = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in packages)
    if sums.exists() and sums.read_text(encoding="ascii") != expected:
        raise ValueError("SHA256SUMS does not match the distribution archives")
    with tempfile.TemporaryDirectory(prefix="agent-immunity-dist-") as tmp:
        outside = Path(tmp).resolve()
        if outside.is_relative_to(REPO):
            raise ValueError("Set the system temporary directory outside the source repository")
        for package, label in zip(packages, ("wheel", "sdist"), strict=True):
            smoke_install(package, outside / label, upgrade_interop=(args.upgrade_interop and label == "wheel"))
    sums.write_bytes(expected.encode("ascii"))
    print(expected, end="")


if __name__ == "__main__":
    sys.path.insert(0, str(REPO))
    main()
