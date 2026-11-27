import sys

from diylm.agent.__main__ import parse_args, server_command


def test_no_server_args_by_default():
    a = parse_args([])
    assert a.server_arg == []
    assert server_command(a) == [sys.executable, "-m", "diylm.server"]


def test_server_args_are_passed_through_in_order():
    a = parse_args(["--server-arg=--trigger-method", "--server-arg=manual",
                    "--server-arg=--camera", "--server-arg=cam1=1"])
    assert server_command(a) == [sys.executable, "-m", "diylm.server",
                                 "--trigger-method", "manual", "--camera", "cam1=1"]
