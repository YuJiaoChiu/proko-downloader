# Proko 课程下载器

自动下载 [Proko](https://www.proko.com) 课程的视频、字幕、笔记和附件文件。

## 功能

- 📹 **视频下载** — 从下载区或 Vimeo 获取最高质量视频
- 💬 **字幕下载** — 自动获取 VTT 字幕并转换为 SRT 格式（支持中/英文优先）
- 📝 **笔记保存** — 将课程笔记保存为 HTML 文件
- 📦 **附件下载** — 下载所有非视频附件（3D模型、图片包、PSD 等）
- ⏭ **断点续传** — 自动跳过已下载的文件，支持查漏补缺
- 📊 **汇总报告** — 下载完成后输出详细的成功/失败统计
- 💾 **设置记忆** — 自动保存和恢复所有表单设置

## 依赖

```bash
pip install requests beautifulsoup4
```

## 使用方法

1. 准备好 Proko 的 Cookie 文件（JSON 格式）
2. 运行下载器：

```bash
python3 proko_downloader.py
```

3. 在 GUI 中填写：
   - 课程首课 URL
   - Cookie 文件路径
   - 输出目录
4. 点击「获取课程列表」
5. 选择要下载的课时
6. 点击「开始下载」

## Cookie 获取

使用浏览器扩展（如 [EditThisCookie](https://www.editthiscookie.com/)）导出 Proko 网站的 Cookie 为 JSON 格式，保存为 `cookies.json`。

## 注意事项

- 下载间隔为 30-60 秒随机延时，避免触发限流
- 建议在稳定的网络环境下使用
- 请勿用于商业用途，仅供个人学习
