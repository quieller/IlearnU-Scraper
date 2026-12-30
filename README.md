# 2BYTE Sync for Windows

[Download 2BYTE Sync](https://sd2bblockhub-production.up.railway.app/downloads/2BYTE-Sync.exe)

One person per block runs this app on Windows with Microsoft Edge. Open the executable and sign in with your iLearnU username and password. No Python installation or terminal is needed for the download.

## Your first sync

A successful scan creates a fresh block on the 2BYTE hub. All classes visible on the iLearnU student dashboard are shared, including classes without posts. Use an account whose classes, post text, dates and links you are authorized to share with your block.

* Give classmates the 10-character invite. They join in 2BYTE and do not need to run Sync.
* Keep the private 16-character operator code to yourself. Use it once within 24 hours at 2BYTE registration or in Profile → My block to claim block admin access.
* Minimize the window to keep checking every 15 minutes. Use Sync now to refresh earlier. Sign out or close the window to stop. Sign in again on the same Windows profile with the same username to resume.
* Moving to another PC or joining an existing managed block requires a private setup code from the block admin. Expand **Connecting an existing block?** before signing in. Starting fresh on another PC creates a separate block.

Credentials go to the official iLearnU login in a temporary Edge session. The app does not save your password. Windows protects the device upload key and temporary operator code under the current user account. The hub receives selected class information and posts, never your password or browser cookies. The app has no startup task.

## Build from source

Use Python 3.11+ on Windows with Microsoft Edge installed. The packaged build uses Python 3.14. Install the dependencies and build from this directory.

```powershell
python -m pip install -r requirements.txt PyInstaller==6.21.0
python -m unittest test_sync
.\build.cmd
```

The output is `dist/2BYTE-Sync.exe`. The build runs an offline startup check. The tests simulate the school and hub, including a return visit and a class with no posts. The Geist license is in `geist-LICENSE.txt`.
