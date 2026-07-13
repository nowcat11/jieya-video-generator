# 解压视频生成器

## 部署到 Render（免费）

一键部署到 Render 云平台，获得一个 `https://xxxx.onrender.com` 的固定网址。

### 第一步：创建 GitHub 仓库

1. 打开 https://github.com 并登录
2. 点击右上角 `+` → `New repository`
3. 仓库名称输入 `jieya-video-generator`，选择 **Public**
4. **不要勾选** "Add a README" 和 ".gitignore"
5. 点击 `Create repository`

### 第二步：推送代码到 GitHub

在电脑上打开终端（PowerShell），依次运行：

```bash
# 先进入项目目录
cd D:\bs

# 初始化 Git 并提交代码
git init
git add .
git commit -m "first commit"

# 连接你的 GitHub 仓库（把下面的 YOUR_USERNAME 换成你的 GitHub 用户名）
git remote add origin https://github.com/YOUR_USERNAME/jieya-video-generator.git
git branch -M main
git push -u origin main
```

### 第三步：在 Render 上部署

1. 打开 https://dashboard.render.com 注册账号（可以用 GitHub 直接登录）
2. 点击 `New +` → `Blueprint`
3. 选 `jieya-video-generator` 这个仓库
4. Render 会自动识别 `render.yaml` 的配置
5. 点击 `Apply`，等待部署完成（约 3-5 分钟）

部署完成后，你会得到一个网址：`https://jieya-video-generator.onrender.com`

### 注意事项

- Render 免费版 15 分钟无人访问后会休眠，再次访问需要等约 30 秒「唤醒」
- 上传的文件和生成的视频在服务器重启后会丢失（部署在演示环境）
- 如需永久使用，建议后续升级到付费计划或改用 Cloudflare Tunnel
