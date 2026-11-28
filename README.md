# fmsg terminal

A cross-platform terminal interface for [fmsg](https://fmsg.ai/). Read messages as they arrive, keep a reply editor open beneath the feed, and send replies to participants found in the conversation. The client uses a separately installed `fmsg` CLI and its existing sign-in; it does not bundle the CLI or its executable.

This project is an independent client, not the official fmsg website or CLI.

## Features

- A live feed with received and sent messages, displayed with their text open.
- A thread sidebar with chronological conversations, local search, and an attachment filter. You can return to the combined feed at any time.
- A multiline composer that stays on screen while you read. Sent messages appear in the feed.
- Thread-wide reply recipients discovered from the inbox and sent history visible to your signed-in identity. Review or edit the recipient list before sending.
- Attachment downloads to an explicitly chosen path, without overwriting existing files.
- New messages, older-message loading, manual refresh, and automatic reconnection to the CLI's event stream.
- Keyboard and mouse support, Unicode text, and a choice of Windows, Linux, or macOS launchers.

This client is intentionally smaller than the website. It does not provide every website feature. Non-text message bodies are shown as placeholders; attachments can be saved separately. Read/unread changes, flags, reactions, and website-specific lane layouts are not currently managed by the client.

## Requirements

1. Python **3.9 or later**, including `venv` and `pip`.
2. A compatible [`fmsg` CLI](https://github.com/markmnl/fmsg-cli/releases) installed separately. The client was developed against CLI **v0.4.0**. Choose the binary for your own operating system and processor; Windows executables do not run natively on Linux or macOS.
3. An fmsg account and a server accessible to the CLI. The CLI manages authentication and stores its own credentials.
4. Internet access on first run so the launcher can install the pinned terminal UI dependency in a local virtual environment.

Use a terminal with Unicode and ANSI color support, such as Windows Terminal or a modern Linux/macOS terminal. Very small windows leave less space for the feed and composer.

## Set up the CLI

Download the appropriate [CLI release](https://github.com/markmnl/fmsg-cli/releases) separately, and follow its installation and login instructions. Install the `fmsg` executable on your `PATH`, or place it next to this project's Python files as `fmsg.exe` on Windows or `fmsg` on Linux/macOS. On Unix-like systems, make sure the binary is executable.

The application reuses the CLI's login. For example, in a terminal where `fmsg` is on your PATH:

```sh
fmsg --version
fmsg login
fmsg --json whoami
```

On Windows, use `fmsg.exe` or `./fmsg.exe` as appropriate for your shell. Follow the CLI's prompts and documentation for the credential type supported by your server. Never put tokens, keys, your `.env` file, or the CLI's credential files in a public repository.

By default, this client sets the CLI's server URL to `https://api.fmsg.ai` when neither a `FMSG_API_URL` environment variable nor a corresponding entry in a `.env` file is present. For a different server, set `FMSG_API_URL` **before logging in and launching**, or add it to a local `.env` file beside the client. The CLI reads that file itself; an environment variable takes precedence. Check the [CLI documentation](https://github.com/markmnl/fmsg-cli) for authentication and configuration details.

## Start the client

Clone this repository or download its source. The executable is not included: complete the CLI setup above separately.

## Screenshot

<img src="./fmsg-terminal-ss.jpg" alt="ScreenShot" width="50%" height="50%">


### Windows

Double-click `Start-FMSG-Python.cmd`, or run it from a terminal in the project directory. On first run it creates `.venv` and installs the dependencies. It looks for a usable Python installation and can fall back to a Python bundled with Codex when available.

### Linux and macOS

From a terminal in the project directory:

```sh
chmod +x start-fmsg.sh
./start-fmsg.sh
```

The script creates `.venv` and installs the dependencies on first run. Some Linux distributions package `venv` separately from Python.

### Manual setup

On Linux or macOS, run `python3 -m venv .venv`. On Windows, use `py -3 -m venv .venv` or `python -m venv .venv`, depending on your Python installation.

Activate the environment using your shell's normal activation command, then run:

```sh
python -m pip install -r requirements.txt
python fmsg_client.py
```

You can choose a CLI executable explicitly with `python fmsg_client.py --fmsg /path/to/fmsg`, or set the `FMSG_EXECUTABLE` environment variable. Otherwise the client looks for the platform-specific binary beside the script, then `fmsg` on PATH. Its subprocesses run in the project directory, so a local `.env` is read from there.

The virtual environment is specific to the OS and Python installation that created it. Recreate it after moving the project to a different machine or removing that Python installation.

## Read and reply

The feed combines recent received and sent messages. Select a message with the mouse or arrow keys; use **Page Up** and **Page Down** to scroll. The left sidebar groups loaded messages into threads; choose a thread to read it in chronological order, or choose **All messages** to return to the combined feed. A **partial** label means a parent is missing from the loaded history or is inaccessible. Press **Ctrl+R** or click **Reply** to focus the editor. Press **Enter** for a new line and **Ctrl+Enter** or **Send** to send. The live indicator shows connection state; after a reconnect the client refreshes the feed.

| Control | Action |
| --- | --- |
| Ctrl+R | Reply to the selected message |
| Ctrl+Enter | Send the current message |
| Ctrl+N | Start a new message |
| Ctrl+T | Focus the thread list |
| Ctrl+F | Focus search |
| F4 | Save an attachment from the selected message |
| F5 | Refresh |
| Ctrl+Q | Quit |
| Older | Load another page of messages |

Search covers the sender, recipients, topic, and message bodies in the **loaded** received and sent history. Bodies are indexed in the background, so results may appear as loading finishes. It is not a server-wide search; use **Older** to bring more history into scope. **Files: only** narrows the loaded list to messages or threads with attachments. Opening a thread shows the whole loaded conversation for context. Sending clears an active search or file filter so the new reply is visible.

Select a message and choose **Files** or press **F4** to choose an attachment and a destination. The client downloads to a private temporary location and creates the destination without replacing an existing file, including an existing symbolic link. The destination's filesystem must support hard links; otherwise saving fails safely. Enter a different destination if a file already exists.

To avoid changing the destination of text already being written, select the intended message before composing. When replying, the editable recipient field is initially filled with people found in the selected message's connected thread, including other branches, excluding the signed-in identity. The scan uses messages and add-to recipients that identity can see. It may take time for a large history.

**Review recipients before sending.** Thread-wide recipients may include people who were not recipients of the selected message. The client warns when it finds a missing parent, but no client can identify participants or branches the signed-in identity cannot see; the list can therefore be incomplete even without a warning. Some servers may reject a reply if a recipient cannot access its parent. Editing the recipient field is the way to choose a narrower or corrected audience.

## Configuration

| Setting | Purpose |
| --- | --- |
| `FMSG_API_URL` | Server URL passed to the CLI. Defaults to `https://api.fmsg.ai` as described above. |
| `FMSG_EXECUTABLE` | Override the path to the separately installed CLI. `--fmsg` takes precedence. |
| `.env` | Optional local configuration read by the CLI in the project directory. Keep it private. |

The CLI may support additional environment variables and credentials. They are passed through to child processes; consult its own documentation. The application does not require your key to be entered into its interface.

## Troubleshooting

- **CLI not found:** Install the correct `fmsg` binary, add it to PATH, put it beside the client, or use `--fmsg` / `FMSG_EXECUTABLE`.
- **Login or connection errors:** Check `FMSG_API_URL`, network access, and `fmsg --json whoami` from the same environment. An expired credential may require a new `fmsg login`.
- **No live updates:** Check the connection status. The client retries a failed watch connection and refreshes after reconnection.
- **Reply participants are incomplete:** Some messages or parent links might not be visible to your account. Inspect and edit the displayed recipients before sending.
- **Send fails:** Your text remains in the editor. A group reply is created as a draft before it is sent; check the reported draft and delivery status in the CLI or website before retrying to avoid duplicates.
- **Launcher or dependency installation fails:** Check the Python version, `venv`, `pip`, and network access. If the underlying Python installation moved or was removed, recreate the local `.venv`.
- **Characters or keys look wrong:** Use a Unicode-capable terminal and font. Terminal support for shortcuts varies; the on-screen buttons are alternatives.

## Development and tests

After installing dependencies, run:

```sh
python -m unittest discover -s tests -p 'test*.py' -v
```

The automated suite uses test doubles for messaging; do not configure tests to send to real people. Some Windows-specific integration tests may be skipped on other operating systems. Do not commit account-specific logs, message bodies, authentication data, `.env`, local virtual environments, or downloaded CLI binaries.

Issues and contributions are welcome through this repository's GitHub issue tracker. When reporting a problem, remove messages, addresses, tokens, logs containing personal data, and other private information before posting.

## License

The client code in this repository is available under the [MIT License](LICENSE). The separately obtained `fmsg` CLI and third-party dependencies have their own licenses.
