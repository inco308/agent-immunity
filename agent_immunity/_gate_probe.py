"""临时探针：确认 CI 质量门在违规时变红。验证完即关闭本 PR。"""

import subprocess


def probe(command: str) -> int:
    value = 42
    subprocess.run(command, shell=True)
    return value
