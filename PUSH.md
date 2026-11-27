# 怎么把这个仓库推到 GitHub

这个仓库已经在本地 `git init` 并提交好了（1 个 commit，14 个文件）。
**还差一步：推送到 GitHub 需要你的凭据**——我这边没有任何 GitHub 凭证：

- 无 `gh` CLI（`dnf install gh` 可装，`gh.x86_64 2.104.0-1.fc45`）
- 无 `~/.config/gh/hosts.yml`
- 无 `~/.git-credentials` / `~/.netrc`
- 无 SSH key（`~/.ssh/` 只有 `known_hosts`）
- 无 `GITHUB_TOKEN` / `GH_TOKEN` 环境变量
- `api.github.com` 匿名访问被限流（`403 API rate limit exceeded`）

匿名可以 `git ls-remote` 公开仓库，但**不能创建仓库、不能 push**。

---

## 方案 A：你有 Personal Access Token（最快）

在 <https://github.com/settings/tokens> 建一个 classic token，勾 `repo` 权限，然后：

```bash
cd /path/to/warsaw-notes

# 1. 建仓库（用 API，不用 gh）
curl -sS -X POST https://api.github.com/user/repos \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  -d '{"name":"warsaw-risingos-notes","description":"Redmi K100 / K90 Ultra (warsaw) RisingOS 适配实录","private":false}'

# 2. 推送
git remote add origin https://github.com/<你的用户名>/warsaw-risingos-notes.git
git push -u origin master
```

token 不要写进 URL 后提交到任何文件里。

---

## 方案 B：用 `gh` CLI（交互式登录）

```bash
sudo dnf install -y gh
gh auth login          # 跟着提示走，选 HTTPS + browser/device code
gh repo create warsaw-risingos-notes --public --source=. --push
```

---

## 方案 C：SSH key

```bash
ssh-keygen -t ed25519 -C "warsaw-notes"
cat ~/.ssh/id_ed25519.pub
# 把这行贴到 https://github.com/settings/keys
ssh -T git@github.com          # 验证

# 在 GitHub 网页上手动建好空仓库后：
git remote add origin git@github.com:<你的用户名>/warsaw-risingos-notes.git
git push -u origin master
```

---

## 方案 D：不推 GitHub，先让 NAS agent 用

已经做好了——仓库打了个 tar 放到 NAS：

```
//192.168.2.191/Document/deepseekharness-workspace/warsaw-risingos-build/warsaw-notes/warsaw-notes-repo.tar.gz
```

NAS 上的 agent 解包即可：

```bash
cd /vol1/1000/Document/deepseekharness-workspace/warsaw-risingos-build/warsaw-notes
tar xzf warsaw-notes-repo.tar.gz
# 得到 warsaw-repo/ 目录，直接读 docs/ 与 tools/
```

另外 workspace 里也留了一份可用的：
`/home/saozhengovo/文档/deepseek-harness/default-workspace/warsaw-notes/`

---

## 推送前的检查

```bash
cd /path/to/warsaw-notes
git log --oneline                 # 应该看到 1 个 commit
git status                        # 应该 clean
cat .gitignore                    # 确认 *.img / *.pem 都被忽略
python3 tools/avb_inspect.py --help
python3 tools/avb_selfcheck.py --help
python3 tools/bootimg_info.py --help
```

确认仓库里没有镜像和密钥：

```bash
git ls-files | grep -E '\.(img|zip|tgz|pem|pk8)$' && echo "!! 有不该提交的文件" || echo "OK：无镜像/密钥"
```
