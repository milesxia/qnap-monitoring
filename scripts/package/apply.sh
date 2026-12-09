#!/usr/bin/env bash
# QNAP Monitoring V11 预览包：在 Codespace 里应用提交并完整验证。
# 只在本地操作：不推送到 GitHub，也不推送到 Docker Hub。
set -uo pipefail

PACKAGE="qm-v11-preview-1d"
BASE="555ce6db506af8b3efff6e5e791bad0620fe704f"
# First commit of the QNAP Monitoring repository: identifies the project.
ROOT="a472f7b8ebfed0f910d17f3f6dfc5714c9837c34"
BRANCH="v11-alpha1-integration"
IMAGE="qnap-monitoring:v11-preview-1"
SMOKE_NAME="qm-v11-preview-smoke"
SMOKE_PORT="13300"
PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$PKG_DIR/logs"
SKIP_IMAGE=0

usage() {
  cat <<'USAGE'
用法：bash apply.sh [--skip-image]
  --skip-image   跳过 Docker 镜像构建和启动检查（只应用提交、跑测试、构建前端）
USAGE
}

for arg in "$@"; do
  case "$arg" in
    --skip-image) SKIP_IMAGE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$arg"; usage; exit 2 ;;
  esac
done

mkdir -p "$LOG_DIR"
step() { printf '\n==> %s\n' "$*"; }
ok() { printf '    ✓ %s\n' "$*"; }
warn() { printf '    ! %s\n' "$*"; }
fail() {
  printf '\n✗ %s\n' "$1" >&2
  if [ -n "${2:-}" ] && [ -f "$2" ]; then
    printf -- '---- 日志最后 40 行（完整日志：%s）----\n' "$2" >&2
    tail -n 40 "$2" >&2
  fi
  printf '\n没有推送任何东西。可以把上面的输出发给 Claude。\n' >&2
  exit 1
}

step "1/7 检查预览包"
(cd "$PKG_DIR" && sha256sum --quiet -c SHA256SUMS) || fail "预览包文件不完整或被改动过，请重新上传 zip。"
ok "文件校验通过"

has_base() { git -C "$1" cat-file -e "${BASE}^{commit}" 2>/dev/null; }
same_project() { git -C "$1" cat-file -e "${ROOT}^{commit}" 2>/dev/null; }

# Git repositories under a folder, skipping dependency and editor caches.
list_repos() {
  find "$1" -maxdepth "$2" \( -name node_modules -o -name .cache -o -name .vscode-server -o -name .vscode-remote -o -name .npm \) -prune \
    -o -name .git -print 2>/dev/null | while read -r marker; do dirname "$marker"; done
}
matching() { while read -r dir; do [ -n "$dir" ] && "$1" "$dir" && printf '%s\n' "$dir"; done; }
count_lines() { printf '%s' "$1" | grep -c . || true; }

REPO=""
CURRENT_REPO="$(git rev-parse --show-toplevel 2>/dev/null || true)"
if [ -n "$CURRENT_REPO" ] && { has_base "$CURRENT_REPO" || same_project "$CURRENT_REPO"; }; then
  REPO="$CURRENT_REPO"
else
  ok "当前目录${CURRENT_REPO:+所在的仓库 $CURRENT_REPO }不是 QNAP Monitoring，正在查找…"
  ALL="$( { list_repos /workspaces 6; list_repos "$HOME" 4; } | sort -u)"
  WITH_BASE="$(printf '%s\n' "$ALL" | matching has_base)"
  SAME="$(printf '%s\n' "$ALL" | matching same_project)"
  if [ "$(count_lines "$WITH_BASE")" = "1" ]; then
    REPO="$WITH_BASE"
  elif [ "$(count_lines "$WITH_BASE")" = "0" ] && [ "$(count_lines "$SAME")" = "1" ]; then
    REPO="$SAME"
  elif [ -n "$WITH_BASE$SAME" ]; then
    printf '%s\n' "${WITH_BASE:-$SAME}" | sed 's/^/  /' >&2
    fail "找到多个 QNAP Monitoring 仓库（见上），为避免改错地方，已停止。请 cd 到要用的那个仓库再运行。"
  else
    printf '\n找到的 Git 仓库：\n' >&2
    printf '%s\n' "$ALL" | while read -r dir; do
      [ -n "$dir" ] && printf '  %s  [%s] %s\n' "$dir" "$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null)" "$(git -C "$dir" log -1 --format='%h %s' 2>/dev/null)"
    done | head -n 20 >&2
    fail "没有找到 QNAP Monitoring 仓库。请把上面的列表发给 Claude。"
  fi
fi
cd "$REPO" || fail "无法进入仓库目录 $REPO"
CURRENT_BRANCH="$(git symbolic-ref --quiet --short HEAD || echo "（未在任何分支上）")"
ok "QNAP Monitoring 仓库：$REPO，当前分支：$CURRENT_BRANCH"

step "2/7 检查仓库状态"
if has_base "$REPO"; then
  ok "仓库里已有 V11 基线提交 ${BASE:0:7}"
else
  ok "仓库里还没有 V11 的提交（当前在 $(git log -1 --format='%h %s')），会从包里完整导入"
fi
if [ ! -f app/main.py ]; then
  ok "当前分支 $CURRENT_BRANCH 是另一套目录结构；接下来会切换到 $BRANCH，$CURRENT_BRANCH 本身不会被改动"
fi
CHANGED="$(git status --porcelain --untracked-files=no)"
if [ -n "$CHANGED" ]; then
  printf '%s\n' "$CHANGED" >&2
  fail "上面这些已跟踪的文件有未提交的修改。为避免覆盖，已停止；请先提交，或把情况告诉 Claude。"
fi
ok "没有未提交的修改"
git bundle verify "$PKG_DIR/qm-v11.bundle" >"$LOG_DIR/bundle.log" 2>&1 || fail "提交包校验失败。" "$LOG_DIR/bundle.log"
ok "提交包校验通过"

step "3/7 应用提交到本地分支 $BRANCH"
PREVIOUS="$(git symbolic-ref --quiet --short HEAD || git rev-parse --short HEAD)"
git fetch --quiet "$PKG_DIR/qm-v11.bundle" "+refs/heads/$BRANCH:refs/qm-package/$BRANCH" 2>"$LOG_DIR/fetch.log" || fail "读取提交包失败。" "$LOG_DIR/fetch.log"
NEW="$(git rev-parse "refs/qm-package/$BRANCH")"
git merge-base --is-ancestor "$BASE" "$NEW" || fail "提交包不包含 V11 基线 555ce6d，已停止。"
git merge-base --is-ancestor "$ROOT" "$NEW" || fail "提交包不是 QNAP Monitoring 的历史，已停止。"
git cat-file -e "$NEW:app/main.py" 2>/dev/null && git cat-file -e "$NEW:frontend/package.json" 2>/dev/null || fail "提交包里没有 QNAP Monitoring 的代码，已停止。"
if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  OLD="$(git rev-parse "refs/heads/$BRANCH")"
  if [ "$OLD" = "$NEW" ]; then
    ok "分支已经是这个包的版本"
  elif git merge-base --is-ancestor "$OLD" "$NEW"; then
    if [ "$PREVIOUS" = "$BRANCH" ]; then
      git merge --ff-only --quiet "$NEW" || fail "快进合并失败（可能有未跟踪的文件挡住了新文件）。"
    else
      git update-ref "refs/heads/$BRANCH" "$NEW" "$OLD" || fail "更新分支失败。"
    fi
    ok "分支从 ${OLD:0:7} 快进到 ${NEW:0:7}"
  elif git merge-base --is-ancestor "$NEW" "$OLD"; then
    fail "分支 $BRANCH 上已有这个包之后的提交（应用过更新的包，或在 Codespace 里直接提交过），没有改动任何东西。"
  else
    fail "分支 $BRANCH 上有包里没有的提交（可能在 Codespace 里直接改过）。为避免覆盖，已停止。"
  fi
else
  git branch "$BRANCH" "$NEW" || fail "创建分支失败。"
  ok "新建分支 $BRANCH"
fi
if [ "$(git symbolic-ref --quiet --short HEAD)" != "$BRANCH" ]; then
  git switch --quiet "$BRANCH" 2>"$LOG_DIR/switch.log" || fail "切换到 $BRANCH 失败（可能有未跟踪的文件和新文件同名）。" "$LOG_DIR/switch.log"
fi
COUNT="$(git rev-list --count "$PREVIOUS..HEAD" 2>/dev/null || echo "?")"
ok "当前在 $BRANCH（${NEW:0:7}），比原来所在的 $PREVIOUS 多 $COUNT 个提交"
git log --oneline "$PREVIOUS..HEAD" 2>/dev/null | head -n 30 | sed 's/^/      /'

step "4/7 后端测试"
PY="$(command -v python3 || command -v python)" || fail "找不到 Python。"
if ! "$PY" -m pip install -q -r requirements.txt pytest httpx >"$LOG_DIR/pip.log" 2>&1; then
  warn "安装 Python 依赖时出错，先尝试直接运行测试（详情：$LOG_DIR/pip.log）"
fi
"$PY" -m pytest -q -p no:cacheprovider >"$LOG_DIR/pytest.log" 2>&1 || fail "后端测试没有全部通过。" "$LOG_DIR/pytest.log"
ok "$(grep -E 'passed|failed' "$LOG_DIR/pytest.log" | tail -n 1)"
# Newer Python versions add deprecation notices; show which kinds, and where from.
WARN_KINDS="$(grep -oE '[A-Za-z]*Warning: .{0,90}' "$LOG_DIR/pytest.log" | sort | uniq -c | sort -rn | head -n 5)"
if [ -n "$WARN_KINDS" ]; then
  warn "测试期间的警告（前 5 类，完整内容见 $LOG_DIR/pytest.log）："
  printf '%s\n' "$WARN_KINDS" | sed 's/^/        /'
fi

step "5/7 前端安装、单元测试和构建"
(cd frontend && npm ci --no-audit --no-fund) >"$LOG_DIR/npm-ci.log" 2>&1 || fail "npm ci 失败。" "$LOG_DIR/npm-ci.log"
ok "依赖已安装"
(cd frontend && npm test) >"$LOG_DIR/npm-test.log" 2>&1 || fail "前端单元测试失败。" "$LOG_DIR/npm-test.log"
ok "前端单元测试：$(grep -E '^(# |ℹ )pass [0-9]+' "$LOG_DIR/npm-test.log" | tail -n 1 | sed -E 's/^(# |ℹ )//')"
(cd frontend && npm run build) >"$LOG_DIR/npm-build.log" 2>&1 || fail "前端构建失败。" "$LOG_DIR/npm-build.log"
if grep -q '\[WARNING\]' "$LOG_DIR/npm-build.log"; then
  warn "前端构建有警告，见 $LOG_DIR/npm-build.log"
fi
ok "前端构建完成"

IMAGE_RESULT="已跳过"
if [ "$SKIP_IMAGE" = "1" ]; then
  step "6/7 Docker 镜像（按参数跳过）"
elif ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  step "6/7 Docker 镜像"
  warn "这台机器上的 Docker 不可用，跳过镜像构建和启动检查"
else
  step "6/7 构建本地镜像 $IMAGE（只在本机，不推送）"
  docker build -t "$IMAGE" . >"$LOG_DIR/docker-build.log" 2>&1 || fail "镜像构建失败。" "$LOG_DIR/docker-build.log"
  ok "镜像构建完成"
  # Only this package's own container and volume are ever removed here.
  docker rm -f "$SMOKE_NAME" >/dev/null 2>&1
  docker volume rm "$SMOKE_NAME-data" >/dev/null 2>&1
  docker run -d --name "$SMOKE_NAME" -p "127.0.0.1:$SMOKE_PORT:3000" -v "$SMOKE_NAME-data:/data" "$IMAGE" >"$LOG_DIR/docker-run.log" 2>&1 \
    || fail "镜像启动失败。" "$LOG_DIR/docker-run.log"
  HEALTHY=0
  for _ in $(seq 1 45); do
    if curl -fsS "http://127.0.0.1:$SMOKE_PORT/api/health" >"$LOG_DIR/health.json" 2>/dev/null; then HEALTHY=1; break; fi
    sleep 2
  done
  PAGE_OK=0
  curl -fsS "http://127.0.0.1:$SMOKE_PORT/" 2>/dev/null | grep -q 'id="app"' && PAGE_OK=1
  docker logs "$SMOKE_NAME" >"$LOG_DIR/container.log" 2>&1
  docker rm -f "$SMOKE_NAME" >/dev/null 2>&1
  docker volume rm "$SMOKE_NAME-data" >/dev/null 2>&1
  [ "$HEALTHY" = "1" ] || fail "容器启动后 90 秒内健康检查没有通过。" "$LOG_DIR/container.log"
  [ "$PAGE_OK" = "1" ] || fail "容器能启动，但首页没有返回前端页面。" "$LOG_DIR/container.log"
  ok "容器启动正常：$(cat "$LOG_DIR/health.json")，首页可以打开；检查用的容器已删除"
  IMAGE_RESULT="$IMAGE（只在这台 Codespace 里）"
fi

step "7/7 完成"
cat <<DONE
    预览包：$PACKAGE
    分支：$BRANCH（${NEW:0:7}），原来所在：$PREVIOUS
    本地镜像：$IMAGE_RESULT
    日志：$LOG_DIR

    没有推送到 GitHub，也没有推送到 Docker Hub。
    切回原来的分支：git switch $PREVIOUS
DONE
if [ "$IMAGE_RESULT" != "已跳过" ]; then
  cat <<DONE
    想在 Codespace 里打开界面看看，可以运行（端口 3300 会自动转发）：
      docker run -d --name qm-v11-preview -p 3300:3000 -v qm-v11-preview-data:/data $IMAGE
    默认账号 qnap / qnap1234（正式版会改为首次启动随机生成）。用完删除：docker rm -f qm-v11-preview
DONE
fi
