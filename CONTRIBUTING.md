# 参与贡献

欢迎提 Issue 和 Pull Request。这是个人的业余项目，回复可能不及时，请多包涵。

## 反馈问题

请尽量写清楚：

- Windows、Cinema 4D 的版本，以及 Antigravity 或 Codex 的版本（面板顶部的状态栏会显示引擎的版本）
- 用的是哪个引擎，是在生图还是在建模
- 怎么做能重现
- 执行日志：在面板底部的日志上点右键，可以复制全部日志

贴日志和截图之前，先看一眼里面有没有不想公开的内容：路径里的用户名、提示词、场景的画面。

最可能遇到的问题是“Antigravity 或 Codex 升级之后不能用了”。插件用到了它们没有公开文档的接口，见 [docs/how-it-works.md](docs/how-it-works.md#容易因为升级而坏的地方)。这类问题请写明升级前后的版本号。

## 开发环境

- Windows，Cinema 4D 2026.4
- Python 3.11 或更新的版本（C4D 2026.4 自带的是 3.11.4）
- 插件和测试都只用 Python 标准库。请不要引入第三方包：插件跑在 C4D 自带的 Python 里，用户没法方便地给它装包
- 源文件是 UTF-8（不带 BOM）、Windows 换行（CRLF）

## 运行测试

在仓库根目录下：

```powershell
python -m unittest discover -s AIImageStudio\tests -t AIImageStudio
```

- 测试不需要 C4D、Antigravity 或 Codex，也不消耗额度
- 提交之前最好用 C4D 自带的 Python 再跑一遍，命令见[使用手册的“开发”一节](AIImageStudio/README.md#开发)
- 有三个测试会碰真实的剪贴板和回收站，默认跳过。设置环境变量 `AISTUDIO_CLIPBOARD_TESTS=1`、`AISTUDIO_RECYCLE_TESTS=1` 之后才会跑
- 装了 pyflakes 的话，在 `AIImageStudio` 目录下运行 `python -m pyflakes imgstudio tests ai_image_studio.pyp tools`，应该没有任何输出
- `AIImageStudio\tools\try_engine.py` 会让 Antigravity 真的生成一张图，消耗一次额度，只在需要从头到尾确认一遍时用

## 改代码的时候

- 先写一个会失败的测试，再改代码让它通过。测试通过公开的函数和类检查行为，不测内部细节
- `imgstudio` 里只有 `ui_dialog.py`、`ui_widgets.py`、`c4d_capture.py`、`scene_backup.py` 用到 `c4d` 模块。新的逻辑尽量放在别的模块里，这样不开 C4D 也能测
- 生图和建模跑在工作线程上，工作线程里不能调用 `c4d` 模块
- 界面上的改动要在 C4D 里实际看过。改完代码要重启 C4D，面板才会用上新代码
- 给用户看的文字（界面、日志、文档）用简体中文，代码里的注释和文档字符串用英文
- 行为变了，记得同步改 [使用手册](AIImageStudio/README.md) 和 [CHANGELOG.md](CHANGELOG.md)

代码怎么分工，见 [docs/how-it-works.md](docs/how-it-works.md#代码结构)。

## 提交 Pull Request

- 一个 PR 只做一件事
- 写明改了什么、为什么改、怎么验证的
- 不要把个人信息提交上来：带真实用户名的路径、真实的对话或会话 ID、令牌。测试里需要这类数据时用编的，比如 `C:\Users\demo\…`
