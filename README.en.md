# AI Image Studio (AI 生图工作台) · Cinema 4D plugin

[简体中文](README.md) | English

![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-blue)
![Cinema 4D 2026.4](https://img.shields.io/badge/Cinema%204D-2026.4-blue)

A Cinema 4D panel that takes a viewport or a render as the reference image and lets the **Antigravity or Codex app that is already signed in on your computer** generate images in the background. When you like a result, the AI can also model it straight into your scene. No API key is needed: it works with your own account and quota.

> The panel itself and the detailed manual are in Simplified Chinese only. This page has what you need to install and use the plugin; Chinese labels are quoted as they appear on screen.

<p>
  <img src="docs/images/panel-main.png" alt="The panel: reference queue, prompt, result gallery and run log" width="400">
  <img src="docs/images/panel-settings.png" alt="The connection and engine settings tab" width="400">
</p>

## Results

One clay-render reference and one prompt, with “严格锁定 3D 构图与透视” (lock the 3D composition and perspective) ticked, at 21:9:

| Reference (C4D viewport) | Codex | Antigravity |
|:---:|:---:|:---:|
| ![Clay-render reference](docs/images/demo-reference.png) | ![Result from Codex](docs/images/demo-codex.jpg) | ![Result from Antigravity](docs/images/demo-antigravity.jpg) |

> Prompt: 把灰模球体渲染成抛光镀铬金属，立方体渲染成胡桃木，地面为哑光混凝土，柔和摄影棚布光 (“render the clay sphere as polished chrome and the cube as walnut, on a matte concrete floor, with soft studio lighting”), with the quick template 产品渲染 (product render).

## Features

- **Capture references**: one click captures the render view (same framing as a Shift+R render, without changing the scene); screen snip, paste from the clipboard, or add a local file; optionally grab every Shift+R render automatically
- **Several references**: the ticked images are numbered 图1, 图2, … in order, and the prompt can refer to them (“use the material of 图2”)
- **Locked composition**: the camera, the perspective and the position and size of the objects in 图1 are kept; what changes is materials, lighting and look
- **Two engines, in the background**: Antigravity (usually 20–40 s per image) or Codex (about 50 s); Cinema 4D stays usable meanwhile
- **Aspect ratios**: 1:1, 2:3, 3:2, 3:4, 4:3, 9:16, 16:9, 21:9, or matched to the reference automatically
- **Result gallery**: browse, turn a result into a reference to iterate on, copy, open its folder; deleting moves files to the Recycle Bin (where the gallery's location has none, it asks before deleting for good)
- **Modeling from an image**: the AI models in the open scene through Cinema 4D's own MCP server, and the log shows every tool it calls. The scene is backed up before each round; you can stop at any time and keep refining in later rounds
- **Quick templates**: product render, automotive, interior/architecture, e-commerce hero shot, concept design; the list is editable

## Requirements

| Item | Requirement |
|---|---|
| System | Windows |
| Cinema 4D | 2026.4 |
| Engine (at least one) | Antigravity 2.x, running and signed in; or the Codex desktop app, signed in (its window need not be open) |
| Modeling | Also needs Cinema 4D's built-in MCP server switched on, see [below](#modeling-as-well) |

The plugin runs on the Python that ships with Cinema 4D; there is no Python or package to install. Every image and every modeling round is charged to the quota of the engine you chose.

It was developed and tested on Windows 10, Cinema 4D 2026.4.0, Antigravity 2.36.0 and Codex 0.171. Other versions are untested.

## Install

1. Download: **Code > Download ZIP** at the top of this page, then unpack it (or `git clone`)
2. In Cinema 4D open **Edit > Preferences**, click **Open Preferences Folder** at the bottom left, and go into its `plugins` folder (create it if it does not exist)
3. Copy the whole `AIImageStudio` folder into it
4. Restart Cinema 4D and open the panel from **Extensions > AI 生图工作台**. It can be docked into the layout

To uninstall, delete `AIImageStudio` from `plugins` and restart Cinema 4D.

## Setting up the engines

### Images only

- **Antigravity**: start Antigravity, sign in, and leave it running while you use the plugin
- **Codex**: install the Codex desktop app and sign in; its window need not be open

Open the panel and choose one under “生图引擎” (image engine) at the top. When the text to its right reads “已连接” (connected) or “已就绪” (ready), you are set. If it says anything else, follow the hint and click “检测” (check).

### Modeling as well

Modeling relies on the MCP server built into Cinema 4D 2026, which lets external AI tools read and change the open scene. **Read [Security and privacy](#security-and-privacy) before you switch it on.**

1. **Switch on Cinema 4D's MCP server**: **Edit > Preferences > MCP**, tick “Allow MCP Server”. Cinema 4D shows a security notice; read it before you decide
2. **Tell the engine about it**, under CLIENTS on the same page:
   - **Codex**: set “MCP Client” to **OpenAI Codex** and click “Update Selected Client”
   - **Antigravity**: set “MCP Client” to **Other**, click “Copy Config”, and add what was copied to Antigravity's MCP configuration file (`%USERPROFILE%\.gemini\config\mcp_config.json` for Antigravity 2.36). It should end up looking like this; the server must be named `cinema4d`, and the address and token are the ones shown on Cinema 4D's MCP page:

     ```json
     {
       "mcpServers": {
         "cinema4d": {
           "type": "http",
           "url": "http://127.0.0.1:5556/mcp",
           "headers": { "Authorization": "Bearer <the Auth Token from Cinema 4D's MCP page>" }
         }
       }
     }
     ```
3. **Restart the engine**: keep Cinema 4D running, quit Codex or Antigravity completely and start it again. They connect to MCP servers only when they start
4. On the panel's “连接与引擎设置” (connection and engine settings) tab, choose the engine and model for modeling

Before each modeling round the plugin checks the modeling engine. If it cannot be used, the log says why and your scene is left untouched.

## Quick start

1. Frame the shot in Cinema 4D and click **捕捉渲染视图** (capture render view) in the panel. You can also snip the screen, paste, or add a local image
2. Write a prompt, for example “render the sphere as polished chrome and the cube as walnut”. Tick **严格锁定 3D 构图与透视** to keep the composition
3. Click **◆ 生图** (generate) and wait a few dozen seconds; the result appears in the gallery below
4. Not happy? Change the prompt and generate again, or click **设为参考图** (use as reference) to build on this result
5. Want a model? Click **▲ 按此图建模** (model from this image) under the gallery and the AI builds the main subject in the open scene. Then capture the view again, write what to change in the prompt box, and click **▲ 按参考图建模** (model from the references) to refine it

Every button and setting is described in the [manual](AIImageStudio/README.md) (Chinese).

## Troubleshooting

**The status reads “未连接，请先启动 Antigravity”** (not connected): start Antigravity, sign in, then click “检测”.

**It reads “找不到 Codex” (Codex not found) or “Codex 没有登录” (not signed in)**: install the Codex desktop app and sign in there. The plugin uses the command-line program that comes with the desktop app; nothing else has to be installed.

**Modeling stops with “Codex 里没有配置 cinema4d 的 MCP”**: go through steps 2 and 3 of [Modeling as well](#modeling-as-well).

**Generating fails**: the log gives the reason the engine itself reported, for example an exhausted quota. Try generating an image directly in Antigravity or Codex to see whether the engine works on its own.

**It stopped working after Antigravity or Codex was updated**: the plugin uses interfaces of theirs that are not publicly documented and may change with an update, see [Known limitations](#known-limitations). An issue stating the versions before and after the update is welcome.

## How it works

The plugin contains no model and calls no cloud service itself. It operates, on your behalf, the AI tools that are already signed in on this computer:

- **Antigravity**: through the service Antigravity runs on this computer (127.0.0.1) it starts a conversation that asks the agent to call its built-in image tool, then collects the image
- **Codex**: it runs the command-line program that comes with the Codex desktop app in the background, asks it to call its built-in image tool, then collects the image
- **Modeling**: it sends your request and the references to the agent, which works on the scene through Cinema 4D's MCP server; the plugin follows the agent's progress and writes it to the log

Diagrams, the code layout and the parts most likely to break with an update are in [docs/how-it-works.md](docs/how-it-works.md) (Chinese).

## Security and privacy

- **Where your data goes**: references and prompts are handed to the engine you chose, and Antigravity or Codex sends them to its own cloud service under its own terms. The plugin itself only talks to this computer; it collects nothing and has no telemetry
- **Modeling means letting an AI operate your scene and your computer.** Once Cinema 4D's MCP server is on, a connected AI tool can read and change the scene. While “Allow exec_python Command” under SECURITY is on, it can also run arbitrary Python inside Cinema 4D, which amounts to full access to this computer. That is what Cinema 4D's MCP server allows, and the plugin cannot prevent it
- **Maxon's notice**: when you enable the MCP server, Cinema 4D warns that connected AI tools can read your whole scene and send it to the AI provider, and that Maxon's license prohibits using Maxon assets to train AI. Make sure your AI provider does not train on your data
- **What the plugin does to limit this**: it backs up the scene before each modeling round (the latest 20 copies are kept by default; the log says so when a backup fails); its rules tell the agent to use only the `cinema4d` tools, to run no commands, to change no files and, unless you ask for it, to leave alone the objects it did not create; Codex runs in a read-only sandbox, with all of its MCP servers and plugins switched off while generating images; a command the agent runs while modeling is marked with ⚠ in the log. These are restraints, not guarantees
- **Advice**: save a copy of an important project before letting the AI model in it, and switch the MCP server off in Cinema 4D's preferences when you are not modeling

## Known limitations

- Windows only: screen snips, the clipboard, the Recycle Bin and more go through Windows interfaces directly
- The interface is in Simplified Chinese only
- The engines decide the resolution; 2K or 4K cannot be chosen. Antigravity makes 1376×768 at 16:9, Codex about 1672×941
- It depends on undocumented internal interfaces of Antigravity and Codex, which may stop working after an update; a quick fix is not guaranteed
- The models on offer are listed in the code (`AIImageStudio/imgstudio/settings.py`) and need updating there when a model is retired or renamed
- Modeling quality is up to the AI: simple furniture and product shapes work reasonably well, complex surfaces come out as rough shapes

The full list is in the [manual](AIImageStudio/README.md#已知限制) (Chinese).

## About the plugin ID

Every Cinema 4D plugin needs an ID of its own. This project currently uses `1000007` (in `AIImageStudio/ai_image_studio.pyp`), one of the IDs Maxon reserves for testing, which is not guaranteed to be unique: if another plugin in your Cinema 4D uses it too, the one that loads second is not registered. If that happens, or if you publish your own version based on this project, get an ID of your own from Maxon (free; the SDK documentation that comes with Cinema 4D names PluginCafe as the place) and change the `PLUGIN_ID` line.

## Layout

```text
AIImageStudio/            the plugin; this is the folder you copy when installing
  ai_image_studio.pyp     plugin entry point
  imgstudio/              the code
  tests/                  unit tests; they need no Cinema 4D and use no quota
  tools/                  small development tools
  README.md               the manual (Chinese)
docs/                     how it works, and images
```

## Contributing and feedback

Issues and pull requests are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md) (Chinese; issues in English are fine). Please attach the run log when reporting a problem: right-click the log at the bottom of the panel to copy all of it.

Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Disclaimer

- This is a personal project. It is not affiliated with, endorsed by or supported by Maxon, Google or OpenAI. Cinema 4D, Antigravity, Codex and other names and trademarks belong to their owners
- The plugin uses these tools through the accounts you are signed in with, and spends your own quota. Whether this kind of use is in line with their terms of service is for you to check
- The software is provided “as is”, without warranty of any kind; see [LICENSE](LICENSE)

## License

[MIT](LICENSE) © 2026 Ming0TZ
