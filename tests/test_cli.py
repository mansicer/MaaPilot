"""按需构建与完整命令树的解析结果必须相同，不执行任何命令处理函数。"""
from maapilot import cli, cliutil


def _groups(parser):
    return parser._subparsers._group_actions[0].choices


def test_only_selected_group_registered():
    groups = _groups(cli.build_parser())
    assert list(groups) == list(cli.GROUPS)
    for name, expected in groups.items():
        selected = _groups(cli._parser_for([name]))
        assert list(selected) == [name]
        assert selected[name].format_help() == expected.format_help()
    assert not _groups(cli._parser_for(["--version"]))


def test_main_does_not_build_full_tree_for_group_help(monkeypatch, capsys):
    def unexpected():
        raise AssertionError("不应构建完整命令树")

    monkeypatch.setattr(cli, "build_parser", unexpected)
    assert cli.main(["lock", "--help"]) == 0
    assert "maapilot lock" in capsys.readouterr().out


def test_fast_path_matches_full_parser(capsys):
    def parse(parser, argv):
        try:
            return parser.parse_known_args(argv)
        except cliutil.CliError as e:
            return e.exit, e.code, e.message, e.hint
        except SystemExit as e:
            return e.code, capsys.readouterr()

    full = cli.build_parser()
    for command in (
        "", "--help", "--version", "--ver lock status", "--version guard allow",
        "unknown", "doctor --brief", "lock status --extra", "guard allow",
        "guard allow 源石 1 --reason 测试", "guard unknown", "guard allow --help",
    ):
        argv = command.split()
        assert parse(cli._parser_for(argv), argv) == parse(full, argv), command
