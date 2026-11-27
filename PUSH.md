# 仓库发布状态

**已发布**：<https://github.com/SaoZhengOvO/warsaw-risingos-notes>（public，master 分支）

## 本地开发与更新

```bash
git clone https://github.com/SaoZhengOvO/warsaw-risingos-notes.git
cd warsaw-risingos-notes

# 改完文档/脚本后
git add -A
git commit -m "docs: ..."
git push
```

## NAS 上的镜像都在

这个仓库**不放镜像**（GB 级，且不适合用 git 分发）。镜像与构建产物在 NAS：

```
//192.168.2.191/Document/deepseekharness-workspace/warsaw-risingos-build/
  dist/RisingOS-9-261126-CORE-COMMUNITY-warsaw-public-test-key-UNTESTED/   ← 9 件套
  warsaw-v5-update-3imgs.zip                                               ← 三镜像热更包
  warsaw-notes/warsaw-notes-flat.tar.gz                                    ← 本文档的扁平快照
```

路径与校验和见 [`docs/artifacts.md`](docs/artifacts.md)。

## 提交前的自检

```bash
# 1. 不该提交的东西（镜像、密钥）
git ls-files | grep -E '\.(img|zip|tgz|pem|pk8)$' \
  && echo "!! 有不该提交的文件" || echo "OK：无镜像/密钥"

# 2. 三个工具都能跑
python3 tools/avb_inspect.py --help >/dev/null && echo "avb_inspect OK"
python3 tools/avb_selfcheck.py --help >/dev/null && echo "avb_selfcheck OK"
python3 tools/bootimg_info.py --help >/dev/null && echo "bootimg_info OK"

# 3. 对真镜像跑一遍（如果手边有）
python3 tools/avb_inspect.py vbmeta.img vbmeta_system.img
python3 tools/avb_selfcheck.py --vbmeta vbmeta.img \
    --vbmeta-system vbmeta_system.img --images ./warsaw_images
```

## 推送使用的认证方式

设备码登录（`gh auth login --web`），token 存在系统 keyring 里。
**没有把任何 token 或密码写进仓库文件**。
