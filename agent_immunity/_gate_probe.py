"""临时探针：确认 CI 质量门在违规时变红。验证完即关闭本 PR。"""

import subprocess


def probe() -> int:
    value: int = "not an integer"
    subprocess.run("echo probe", shell=True)
    return value
