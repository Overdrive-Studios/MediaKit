# MediaKit

Download and convert video and audio. Desktop app for Mac, with a command-line version.

## Files

- `mediakit.py` - command-line tool and shared format tables
- `mediakit_app.py` - desktop window
- `build_mac.sh` - builds `dist/MediaKit.dmg` on a Mac
- `.github/workflows/build-mac.yml` - builds the DMG on GitHub when you push a tag like `v1.0.0`

## Build on your Mac

    ./build_mac.sh /path/to/static/ffmpeg

## Automatic builds

1. Add a repo variable `FFMPEG_MAC_URL` (Settings > Secrets and variables > Actions > Variables) with a link to a static ffmpeg zip for macOS.
2. Push a tag: `git tag v1.0.0 && git push --tags`

The DMG is attached to the release.

## Legal

Only download content you own, have permission to use, or that is licensed for download. Each platform's terms of service apply.
