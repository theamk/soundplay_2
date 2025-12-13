"""platformio "extra script" file"""
import subprocess

#pylint: disable=undefined-variable
Import("env")
env.Append(LINKFLAGS=["--model-large"])

def get_version_build_flags():
    ret = subprocess.run(["git", "describe", "--always"], stdout=subprocess.PIPE, text=True, check=True)
    build_version = ret.stdout.strip()
    build_flag = "-DGIT_VERSION=\\\"" + build_version + "\\\""
    return build_flag

Import("projenv")
projenv.Append(
    CCFLAGS=[get_version_build_flags()]
)
