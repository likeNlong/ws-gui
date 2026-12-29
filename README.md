# WS GUI

一个用 Python 和 Tkinter 写的 WebSocket 桌面调试工具。可以把握手请求和多条消息分开放在同一个窗口里，逐条设置发送次数，再从日志区查看连接状态和响应预览。

[相关微信公众号文章](https://mp.weixin.qq.com/s/3tCceSCmBNhgFZ858z32Eg)

## 运行

需要 Python 3 和 Tkinter。在项目目录中执行以下命令，建议使用虚拟环境。

```bash
python3 -m pip install -r requirements.txt
python3 ws_tester.py
```

如果提示缺少 `tkinter`，请先安装与当前 Python 版本匹配的 Tk 支持。可用 `python3 -m tkinter` 检查能否打开测试窗口。

## 界面

- **握手区**用于填写 WebSocket 的 HTTP 握手请求。
- **消息区**自动识别 JSON、十六进制和普通文本。三种输入最终都通过**二进制帧**发送。
- **日志区**支持搜索，可放在窗口右侧或底部。

## 界面配置

仓库附带 [ws_tester_config.json](./ws_tester_config.json)，预设了较大的字号、右侧日志面板和 2102 × 1050 的窗口。程序启动时会读取脚本同目录下的这份配置。

如果窗口超出屏幕，可在「配置」菜单中选择「重置布局」。也可以在首次启动前移走这个文件，直接使用内置默认值。

## 使用边界

只在自己管理或明确获准的测试环境中使用。当前版本没有校验 WSS 服务器证书，部分端口会使用明文 WS。请使用测试数据，避免填入真实凭据。分享截图前请检查握手内容、连接地址和响应预览。
