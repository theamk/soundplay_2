"""platformio "extra script" file"""
#pylint: disable=undefined-variable
Import("env")
env.Append(LINKFLAGS=["--model-large"])
