"""platformio "extra script" file"""
import subprocess

#pylint: disable=undefined-variable
Import("env")
env.Append(LINKFLAGS=["--model-large"])

def get_version_build_flags():
    ret = subprocess.run("git describe --always --dirty".split(),
                         stdout=subprocess.PIPE, text=True, check=True)
    build_version = ret.stdout.strip()
    # Using _current_ date/time would make non-reproducible builds. But using
    # "commit time" should be fine.
    ret = subprocess.run("env TZ=UTC git show --no-patch --format=%cs".split(),
                         stdout=subprocess.PIPE, text=True, check=True)
    commit_time = ret.stdout.strip()
    return ["-DGIT_VERSION=\\\"" + build_version + "\\\"",
            "-DGIT_COMMIT_TIME=\\\"" + commit_time + "\\\""]

Import("projenv")
projenv.Append(
    CCFLAGS=[get_version_build_flags()]
)
