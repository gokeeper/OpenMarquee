# Direct MiSTer SSH source

Set `log_file_entry=1` in the active MiSTer INI and reload the MiSTer application so it picks up the change. Configure an OpenSSH host alias on the OpenMarquee host with the user and key you normally use for the MiSTer. Verify its host key and confirm that `ssh -o BatchMode=yes mister true` works before enabling the source. OpenMarquee preserves host-key verification and uses the existing SSH configuration. [MiSTer INI option](https://github.com/MiSTer-devel/Main_MiSTer/blob/142930a6f154343f9fb60fc59f750d8f8d372d00/MiSTer.ini#L297), [OpenSSH configuration](https://man.openbsd.org/ssh_config)

```yaml
source:
  type: mister_ssh
  ssh_host: mister
  poll_interval: 1.0
  timeout: 3.0
```

`openmarquee doctor --config config.yaml --check-source` makes one read-only probe. If the source is reachable and reports `unknown`, try from the main menu or after launching a supported game and confirm the active INI setting. If the SSH session closes early, check the alias, key authentication, host trust and availability of `stat` and `head` on the MiSTer. `openmarquee run --config config.yaml` reuses the SSH connection and reconnects after failures.

## Detection contract

Reviewed Main_MiSTer commit `142930a6f154343f9fb60fc59f750d8f8d372d00`. The reader collects fixed fields from `/tmp` and uses file modification times to distinguish a pending or stale state from the current core session. The daemon waits for two matching reads before accepting a snapshot. The detector runs on the OpenMarquee host, and the MiSTer runs a read-only shell command over its existing SSH service. [Core and launch-path writes](https://github.com/MiSTer-devel/Main_MiSTer/blob/142930a6f154343f9fb60fc59f750d8f8d372d00/user_io.cpp#L1290), [Menu state writes](https://github.com/MiSTer-devel/Main_MiSTer/blob/142930a6f154343f9fb60fc59f750d8f8d372d00/menu.cpp#L6327)

- An explicit `Menu` core is idle. An absent core or ambiguous snapshot leaves the previous frame up.
- For arcade, the reader uses the basename of the launched `.mra` in `STARTPATH`. On a slow load, a matching set name in `GAMEID` can corroborate an older MRA path. The reader uses the arcade set from `CORENAME` for ScreenScraper unless a fresh `GAMEID` serial conflicts. Artwork keys include the MRA filename and preserve variants. [Arcade set-name write](https://github.com/MiSTer-devel/Main_MiSTer/blob/142930a6f154343f9fb60fc59f750d8f8d372d00/support/arcade/mra_loader.cpp#L1170)
- For consoles, the reader requires a current `selected` signal and a compatible filename from the current core session. This first adapter recognizes direct NES and SNES selections. Launchers, archive members, discs and programs loaded inside a computer core need separate validation or integration.

Live testing with MiSTer Monitor absent verified Galaga, the NES 240p Test Suite launched from an MGL, file browser navigation and cancellation, and a return to the menu. A second run verified an NES ROM selected through the on-screen menu and recovery after the remote reader was interrupted. The reader used a temporary authenticated OpenSSH connection for these tests. [Live results](../progress.md#m2-mister-sources)
