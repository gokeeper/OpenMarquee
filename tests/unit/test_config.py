from pathlib import Path

import pytest

from openmarquee.config import (
    ConfigError,
    IPixelSettings,
    ManualSettings,
    MonitorSettings,
    SSHSettings,
    load_config,
)
from openmarquee.models import DisplaySpec


def test_xdg_config_and_relative_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    directory = tmp_path / "openmarquee"
    directory.mkdir()
    (directory / "config.yaml").write_text(
        "display: {width: 96, height: 16, output: output/frame.png}\n"
        "artwork: {overrides: mappings.yaml}\n"
        "idle: {policy: blank}\n"
    )
    (directory / "mappings.yaml").write_text("arcade/example game: custom/example.png\n")

    config = load_config()

    assert config.display == DisplaySpec(96, 16)
    assert config.output == directory / "output/frame.png"
    assert config.source == ManualSettings(directory / "game-event.json", 1.0)
    assert config.overrides == {"arcade/example game": Path("custom/example.png")}
    assert config.idle_policy == "blank"


@pytest.mark.parametrize(
    ("yaml", "message"),
    [
        ("display: {width: true}", "display.width"),
        ("display: {height: zero}", "display.height"),
        ("display: {width: 1}\nrender: {margin: 1}", "render.margin"),
        ("display: {output: ./game-event.json}", "display.output"),
        ("display: {type: ipixel}", "display.address"),
        ("display: {type: ipixel, address: invalid}", "display.address"),
        (
            "display: {type: ipixel, address: '11:22:33:44:55:66', brightness: true}",
            "display.brightness",
        ),
        ("display: {type: ipixel, output: frame.png}", "unknown fields"),
        ("source: {poll_interval: .nan}", "source.poll_interval"),
        ("source: {type: mister}", "source.type"),
        ("source: {type: mister_ssh}", "source.ssh_host"),
        ("source: {type: mister_ssh, ssh_host: '-oProxyCommand=x'}", "source.ssh_host"),
        ("source: {type: mister_ssh, ssh_host: mister, timeout: true}", "source.timeout"),
        ("source: {type: mister_monitor, base_url: 'file:///tmp/test'}", "source.base_url"),
        (
            "source: {type: mister_monitor, base_url: 'http://user:password@host'}",
            "source.base_url",
        ),
        ("source: {type: mister_monitor, base_url: 'http://mister:abc'}", "source.base_url"),
        ("source: {type: mister_monitor, event_file: game.json}", "unknown fields"),
        ("artwork: {local_directory: false}", "artwork.local_directory"),
        ("source: {typo: false}", "unknown fields"),
        ("render: {background: red}", "render.background"),
        ("idle: {policy: ignore}", "idle.policy"),
        ("[]", "must be a mapping"),
        ("source: [", "invalid YAML"),
        ("!!python/object:example.Foo {}", "invalid YAML"),
    ],
)
def test_bad_config(tmp_path: Path, yaml: str, message: str) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(yaml)
    with pytest.raises(ConfigError, match=message):
        load_config(config)


def test_override_cannot_escape_artwork_directory(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("artwork: {overrides: mappings.yaml}")
    (tmp_path / "mappings.yaml").write_text("arcade/example: ../outside.png")
    with pytest.raises(ConfigError, match="inside artwork"):
        load_config(config)


def test_ipixel_settings(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("display: {type: ipixel, address: 'ab:cd:12:34:56:78', brightness: 0}")
    settings = load_config(config)
    assert settings.ipixel == IPixelSettings("AB:CD:12:34:56:78", 0)
    assert settings.display == DisplaySpec(128, 32)
    assert settings.output is None


def test_mister_source_settings(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("source: {type: mister_ssh, ssh_host: mister-box}")
    assert load_config(config).source == SSHSettings("mister-box", 1.0, 3.0)
    config.write_text(
        "source: {type: mister_monitor, base_url: 'http://mister:8081/', "
        "poll_interval: 0.5, timeout: 2}"
    )
    assert load_config(config).source == MonitorSettings("http://mister:8081", 0.5, 2.0)


def test_arcade_priority_preserves_console_order_and_media_allowlist(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("artwork: {media_priority: [wheel, marquee]}")
    settings = load_config(path).screenscraper
    assert settings.priority_for("arcade") == ("marquee", "wheel")
    assert settings.priority_for("nes") == settings.priority_for("snes") == ("wheel", "marquee")
    path.write_text("artwork: {media_priority: [wheel-hd, wheel]}")
    assert load_config(path).screenscraper.priority_for("arcade") == ("wheel-hd", "wheel")
    path.write_text("artwork: {arcade_media_priority: [wheel, marquee]}")
    assert load_config(path).screenscraper.priority_for("arcade") == ("wheel", "marquee")
