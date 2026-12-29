#!/usr/bin/env bash
# QNAP Monitoring V11 package: applies the commits in the Codespace, checks
# everything, publishes the multi-arch image to Docker Hub, then pushes the
# branch and version tag to GitHub and moves main forward (fast-forward only).
set -uo pipefail

PACKAGE="qm-v11.0.0-alpha.11-release"
VERSION="11.0.0-alpha.11"
REPOSITORY="milesxia/qnap-monitoring"
PUBLISH=1
GITHUB=1
BASE="555ce6db506af8b3efff6e5e791bad0620fe704f"
# First commit of the QNAP Monitoring repository: identifies the project.
ROOT="a472f7b8ebfed0f910d17f3f6dfc5714c9837c34"
BRANCH="v11-alpha1-integration"
IMAGE="qnap-monitoring:v$VERSION-local"
SMOKE_NAME="qm-v11-release-smoke"
SMOKE_PORT="13300"
BUILDER="qm-multiarch"
PLATFORMS="linux/amd64,linux/arm64"
PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$PKG_DIR/logs"
SKIP_IMAGE=0

usage() {
  cat <<'USAGE'
用法：bash apply.sh [--no-github] [--no-push] [--skip-image]
  --no-github    发布到 Docker Hub，但不推送到 GitHub
  --no-push      做完全部检查和本地镜像，但不发布到 Docker Hub，也不推送到 GitHub
  --skip-image   跳过 Docker 镜像构建、启动检查和发布（只应用提交、跑测试、构建前端）
USAGE
}

for arg in "$@"; do
  case "$arg" in
    --no-github) GITHUB=0 ;;
    --no-push) PUBLISH=0; GITHUB=0 ;;
    --skip-image) SKIP_IMAGE=1; PUBLISH=0; GITHUB=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$arg"; usage; exit 2 ;;
  esac
done

mkdir -p "$LOG_DIR"
STEPS=9
step() { printf '\n==> %s\n' "$*"; }
ok() { printf '    ✓ %s\n' "$*"; }
warn() { printf '    ! %s\n' "$*"; }
PUSHED=0
fail() {
  printf '\n✗ %s\n' "$1" >&2
  if [ -n "${2:-}" ] && [ -f "$2" ]; then
    printf -- '---- 日志最后 40 行（完整日志：%s）----\n' "$2" >&2
    tail -n 40 "$2" >&2
  fi
  if [ "$PUSHED" = "1" ]; then
    printf '\n镜像已经推送到 Docker Hub，但后面的检查没有通过。可以把上面的输出发给 Claude。\n' >&2
  else
    printf '\n没有推送任何东西。可以把上面的输出发给 Claude。\n' >&2
  fi
  exit 1
}

docker_logged_in() {
  local config="${DOCKER_CONFIG:-$HOME/.docker}/config.json"
  [ -f "$config" ] && grep -qE '"(https://index\.docker\.io/v1/|index\.docker\.io|registry-1\.docker\.io)"' "$config"
}

step "1/$STEPS 检查发布包和环境"
(cd "$PKG_DIR" && sha256sum --quiet -c SHA256SUMS) || fail "发布包文件不完整或被改动过，请重新上传 zip。"
ok "文件校验通过"
if [ "$SKIP_IMAGE" = "0" ]; then
  command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 || fail "这台机器上的 Docker 不可用。可以加 --skip-image 只跑测试。"
  ok "Docker 可用"
fi
if [ "$PUBLISH" = "1" ]; then
  docker buildx version >/dev/null 2>&1 || fail "没有 docker buildx，无法构建 amd64 + arm64 镜像。"
  if ! docker_logged_in; then
    fail "还没有登录 Docker Hub。请先运行：
      docker login -u ${REPOSITORY%%/*}
    密码处粘贴 Docker Hub 的 Access Token（在 hub.docker.com → Account settings → Personal access tokens 创建，权限选 Read & Write），
    然后重新运行同一条命令。"
  fi
  ok "已登录 Docker Hub（登录信息只在这台 Codespace 里，本脚本不读取密码）"
fi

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

step "2/$STEPS 检查仓库状态"
if has_base "$REPO"; then
  ok "仓库里已有 V11 基线提交 ${BASE:0:7}"
else
  ok "仓库里还没有 V11 的提交（当前在 $(git log -1 --format='%h %s')），会从包里完整导入"
fi
CHANGED="$(git status --porcelain --untracked-files=no)"
if [ -n "$CHANGED" ]; then
  printf '%s\n' "$CHANGED" >&2
  fail "上面这些已跟踪的文件有未提交的修改。为避免覆盖，已停止；请先提交，或把情况告诉 Claude。"
fi
if [ ! -f app/main.py ]; then
  ok "当前分支 $CURRENT_BRANCH 是另一套目录结构；接下来会切换到 $BRANCH，$CURRENT_BRANCH 本身不会被改动"
fi
ok "没有未提交的修改"
git bundle verify "$PKG_DIR/qm-v11.bundle" >"$LOG_DIR/bundle.log" 2>&1 || fail "提交包校验失败。" "$LOG_DIR/bundle.log"
ok "提交包校验通过"

step "3/$STEPS 应用提交到本地分支 $BRANCH"
PREVIOUS="$(git symbolic-ref --quiet --short HEAD || git rev-parse --short HEAD)"
FROM="$(git rev-parse HEAD)"
git fetch --quiet "$PKG_DIR/qm-v11.bundle" "+refs/heads/$BRANCH:refs/qm-package/$BRANCH" 2>"$LOG_DIR/fetch.log" || fail "读取提交包失败。" "$LOG_DIR/fetch.log"
NEW="$(git rev-parse "refs/qm-package/$BRANCH")"
git merge-base --is-ancestor "$BASE" "$NEW" || fail "提交包不包含 V11 基线 555ce6d，已停止。"
git merge-base --is-ancestor "$ROOT" "$NEW" || fail "提交包不是 QNAP Monitoring 的历史，已停止。"
git cat-file -e "$NEW:app/main.py" 2>/dev/null && git cat-file -e "$NEW:frontend/package.json" 2>/dev/null || fail "提交包里没有 QNAP Monitoring 的代码，已停止。"
if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  OLD="$(git rev-parse "refs/heads/$BRANCH")"
  FROM="$OLD"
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
COUNT="$(git rev-list --count "$FROM..HEAD" 2>/dev/null || echo "?")"
if [ "$COUNT" != "0" ]; then
  ok "当前在 $BRANCH（${NEW:0:7}），比之前的 ${FROM:0:7} 新增 $COUNT 个提交"
  git log --oneline "$FROM..HEAD" 2>/dev/null | head -n 12 | sed 's/^/      /'
  [ "$COUNT" != "?" ] && [ "$COUNT" -gt 12 ] 2>/dev/null && printf '      ……共 %s 个\n' "$COUNT"
fi

step "4/$STEPS 后端测试和项目校验"
PY="$(command -v python3 || command -v python)" || fail "找不到 Python。"
if ! "$PY" -m pip install -q -r requirements.txt pytest httpx >"$LOG_DIR/pip.log" 2>&1; then
  warn "安装 Python 依赖时出错，先尝试直接运行测试（详情：$LOG_DIR/pip.log）"
fi
"$PY" scripts/validate_project.py >"$LOG_DIR/validate.log" 2>&1 || fail "项目校验没有通过。" "$LOG_DIR/validate.log"
ok "$(tail -n 1 "$LOG_DIR/validate.log")"
"$PY" scripts/i18n_extract.py --check >"$LOG_DIR/i18n.log" 2>&1 || fail "界面文字目录和代码不一致。" "$LOG_DIR/i18n.log"
ok "界面文字目录与代码一致"
"$PY" -m pytest -q -p no:cacheprovider >"$LOG_DIR/pytest.log" 2>&1 || fail "后端测试没有全部通过。" "$LOG_DIR/pytest.log"
ok "$(grep -E 'passed|failed' "$LOG_DIR/pytest.log" | tail -n 1)"
# Newer Python versions add deprecation notices; show which kinds, and where from.
WARN_KINDS="$(grep -oE '[A-Za-z]*Warning: .{0,90}' "$LOG_DIR/pytest.log" | sort | uniq -c | sort -rn | head -n 5)"
if [ -n "$WARN_KINDS" ]; then
  warn "测试期间的警告（前 5 类，不影响结果；完整内容见 $LOG_DIR/pytest.log）："
  printf '%s\n' "$WARN_KINDS" | sed 's/^/        /'
fi

step "5/$STEPS 前端安装、单元测试和构建"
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
  step "6/$STEPS 本地镜像（按参数跳过）"
else
  step "6/$STEPS 构建本地镜像并试运行"
  docker build --build-arg "APP_VERSION=$VERSION" -t "$IMAGE" . >"$LOG_DIR/docker-build.log" 2>&1 || fail "镜像构建失败。" "$LOG_DIR/docker-build.log"
  ok "本机架构的镜像构建完成"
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
  PAGE_OK=0; MANIFEST_OK=0; PASSWORD_OK=0
  curl -fsS -o "$LOG_DIR/index.html" "http://127.0.0.1:$SMOKE_PORT/" 2>/dev/null && grep -q 'id="app"' "$LOG_DIR/index.html" && PAGE_OK=1
  curl -fsS -o "$LOG_DIR/manifest.webmanifest" "http://127.0.0.1:$SMOKE_PORT/manifest.webmanifest" 2>/dev/null \
    && grep -q '"standalone"' "$LOG_DIR/manifest.webmanifest" \
    && curl -fsS -o "$LOG_DIR/sw.js" "http://127.0.0.1:$SMOKE_PORT/sw.js" 2>/dev/null \
    && grep -q "qm-shell" "$LOG_DIR/sw.js" \
    && curl -fsS -o /dev/null "http://127.0.0.1:$SMOKE_PORT/icon-192.png" 2>/dev/null && MANIFEST_OK=1
  # Every exporter must be up, not only the web panel (ports 9273-9278 inside the container).
  EXPORTERS_OK=0
  for _ in $(seq 1 15); do
    if docker exec "$SMOKE_NAME" python3 -I -c 'import sys, urllib.request
bad = []
for port in (9273, 9274, 9275, 9276, 9277, 9278):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3).read()
    except Exception as exc:
        bad.append(f"{port}: {exc}")
print("; ".join(bad) or "all six exporter ports answer")
sys.exit(1 if bad else 0)' >"$LOG_DIR/exporters.txt" 2>&1; then EXPORTERS_OK=1; break; fi
    sleep 2
  done
  docker logs "$SMOKE_NAME" >"$LOG_DIR/container.log" 2>&1
  grep -q "Initial password" "$LOG_DIR/container.log" && PASSWORD_OK=1
  VERSION_LINE=0
  grep -q "QNAP Monitoring $VERSION starting" "$LOG_DIR/container.log" && VERSION_LINE=1
  docker rm -f "$SMOKE_NAME" >/dev/null 2>&1
  docker volume rm "$SMOKE_NAME-data" >/dev/null 2>&1
  [ "$HEALTHY" = "1" ] || fail "容器启动后 90 秒内健康检查没有通过。" "$LOG_DIR/container.log"
  grep -q "\"$VERSION\"" "$LOG_DIR/health.json" || fail "容器报告的版本不是 $VERSION：$(cat "$LOG_DIR/health.json")"
  [ "$PAGE_OK" = "1" ] || fail "容器能启动，但首页没有返回前端页面。" "$LOG_DIR/container.log"
  [ "$MANIFEST_OK" = "1" ] || fail "容器里缺少 PWA 文件（清单、Service Worker 或图标）。" "$LOG_DIR/container.log"
  [ "$PASSWORD_OK" = "1" ] || fail "首次启动没有在日志里打印随机管理员密码。" "$LOG_DIR/container.log"
  [ "$VERSION_LINE" = "1" ] || fail "容器日志里没有 QNAP Monitoring $VERSION starting 这一行。" "$LOG_DIR/container.log"
  [ "$EXPORTERS_OK" = "1" ] || fail "采集程序没有全部运行：$(cat "$LOG_DIR/exporters.txt")" "$LOG_DIR/container.log"
  ok "试运行正常：$(cat "$LOG_DIR/health.json")；首页、PWA 文件、首次启动的随机密码和六个采集端口都正常；试运行的容器已删除"
  docker run --rm --entrypoint sh "$IMAGE" -c 'docker-compose version --short' >"$LOG_DIR/image-tools.log" 2>&1 \
    || fail "镜像里的 Docker Compose 无法运行。" "$LOG_DIR/image-tools.log"
  COMPOSE_VERSION_FOUND="$(sed -n 1p "$LOG_DIR/image-tools.log")"
  IMAGE_MB="$(( $(docker image inspect -f '{{.Size}}' "$IMAGE") / 1048576 ))"
  ok "镜像 ${IMAGE_MB} MB（未压缩）；Docker Compose ${COMPOSE_VERSION_FOUND}"
  IMAGE_RESULT="$IMAGE（只在这台 Codespace 里）"
fi

PUBLISHED="未发布"
if [ "$PUBLISH" = "0" ]; then
  step "7/$STEPS 发布到 Docker Hub（按参数跳过）"
else
  step "7/$STEPS 构建 amd64 + arm64 镜像并发布到 Docker Hub"
  warn "arm64 部分在模拟器里构建，通常需要几分钟，请不要关闭这个终端"
  if [ -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
    ok "arm64 模拟器已就绪"
  else
    docker run --privileged --rm tonistiigi/binfmt --install arm64 >"$LOG_DIR/binfmt.log" 2>&1 \
      || fail "安装 arm64 模拟器失败。" "$LOG_DIR/binfmt.log"
    ok "已安装 arm64 模拟器"
  fi
  if docker buildx inspect "$BUILDER" >/dev/null 2>&1; then
    docker buildx use "$BUILDER"
  else
    docker buildx create --name "$BUILDER" --driver docker-container --use >"$LOG_DIR/buildx.log" 2>&1 \
      || fail "创建多架构构建器失败。" "$LOG_DIR/buildx.log"
  fi
  docker buildx inspect --bootstrap >"$LOG_DIR/buildx.log" 2>&1 || fail "多架构构建器启动失败。" "$LOG_DIR/buildx.log"
  grep -q "linux/arm64" "$LOG_DIR/buildx.log" || fail "构建器不支持 linux/arm64。" "$LOG_DIR/buildx.log"
  ok "多架构构建器就绪"
  START=$(date +%s)
  docker buildx build --builder "$BUILDER" --platform "$PLATFORMS" --build-arg "APP_VERSION=$VERSION" \
    --label "org.opencontainers.image.revision=$NEW" \
    -t "$REPOSITORY:$VERSION" -t "$REPOSITORY:latest" --progress=plain --push . >"$LOG_DIR/publish.log" 2>&1 &
  BUILD_PID=$!
  TICKS=0
  while kill -0 "$BUILD_PID" 2>/dev/null; do
    sleep 5
    TICKS=$((TICKS + 1))
    if [ $((TICKS % 12)) = 0 ] && kill -0 "$BUILD_PID" 2>/dev/null; then
      printf '      已用 %s 分钟…\n' "$(( ($(date +%s) - START) / 60 ))"
    fi
  done
  if ! wait "$BUILD_PID"; then
    if grep -qiE "insufficient.scope|unauthorized|denied" "$LOG_DIR/publish.log"; then
      fail "推送被 Docker Hub 拒绝：登录用的令牌没有推送权限，或账号不是 ${REPOSITORY%%/*}。
    请在 hub.docker.com → Account settings → Personal access tokens 新建一个 Read & Write 权限的令牌，
    再运行 docker login -u ${REPOSITORY%%/*} 粘贴新令牌（直接覆盖旧的登录，不用先退出），然后重新运行同一条命令。" "$LOG_DIR/publish.log"
    fi
    fail "构建或推送失败。" "$LOG_DIR/publish.log"
  fi
  PUSHED=1
  ok "已推送 $REPOSITORY:$VERSION 和 $REPOSITORY:latest（用时 $(( ($(date +%s) - START) / 60 )) 分钟）"
  docker buildx imagetools inspect "$REPOSITORY:$VERSION" >"$LOG_DIR/published.txt" 2>&1 || fail "无法从 Docker Hub 读取刚发布的镜像。" "$LOG_DIR/published.txt"
  for platform in linux/amd64 linux/arm64; do
    grep -q "Platform:[[:space:]]*$platform" "$LOG_DIR/published.txt" || fail "Docker Hub 上的镜像缺少 $platform。" "$LOG_DIR/published.txt"
  done
  DIGEST="$(grep -m1 -E '^Digest:' "$LOG_DIR/published.txt" | awk '{print $2}')"
  ok "Docker Hub 上已有 amd64 和 arm64 两种架构，摘要 ${DIGEST:-（见 $LOG_DIR/published.txt）}"
  PUBLISHED="$REPOSITORY:$VERSION 和 :latest"
  if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null; then
    [ "$(git rev-parse "v$VERSION^{commit}")" = "$NEW" ] || warn "本地已有标签 v$VERSION 指向别的提交，没有改动它"
  else
    git -c user.name=Claude -c user.email=noreply@anthropic.com tag -a "v$VERSION" "$NEW" -m "QNAP Monitoring $VERSION" && ok "已在本地打标签 v$VERSION"
  fi
fi

# GitHub comes last: the image is already published, so a problem here
# only skips GitHub and says so; it never undoes the release.
GITHUB_RESULT="没有推送"
if [ "$GITHUB" = "0" ] || [ "$PUSHED" != "1" ]; then
  step "8/$STEPS 推送到 GitHub（跳过）"
elif ! git remote get-url origin >/dev/null 2>&1; then
  step "8/$STEPS 推送到 GitHub"
  warn "这个仓库没有 origin，没有推送"
else
  step "8/$STEPS 推送到 GitHub（$(git remote get-url origin)）"
  if ! git fetch --quiet origin >"$LOG_DIR/github.log" 2>&1; then
    warn "连不上 GitHub，没有推送（详情：$LOG_DIR/github.log）"
  elif ! git push --quiet origin "refs/heads/$BRANCH:refs/heads/$BRANCH" "refs/tags/v$VERSION:refs/tags/v$VERSION" >>"$LOG_DIR/github.log" 2>&1; then
    warn "推送分支和标签失败，没有改动 GitHub 上的 main（详情：$LOG_DIR/github.log）"
  else
    ok "已推送分支 $BRANCH 和标签 v$VERSION"
    GITHUB_RESULT="分支 $BRANCH 和标签 v$VERSION"
    REMOTE_MAIN="$(git rev-parse -q --verify refs/remotes/origin/main || true)"
    if [ -z "$REMOTE_MAIN" ]; then
      warn "GitHub 上没有 main 分支，没有改动"
    elif [ "$REMOTE_MAIN" = "$NEW" ]; then
      ok "GitHub 上的 main 已经是这个版本"
      GITHUB_RESULT="$GITHUB_RESULT，main 已是 ${NEW:0:7}"
    elif git merge-base --is-ancestor "$REMOTE_MAIN" "$NEW"; then
      if git push --quiet origin "$NEW:refs/heads/main" >>"$LOG_DIR/github.log" 2>&1; then
        ok "GitHub 上的 main 从 ${REMOTE_MAIN:0:7} 前进到 ${NEW:0:7}"
        GITHUB_RESULT="$GITHUB_RESULT，main 前进到 ${NEW:0:7}"
      else
        warn "main 推送被拒绝（可能开了分支保护），请在 GitHub 上开 PR 把 $BRANCH 合并到 main（详情：$LOG_DIR/github.log）"
      fi
    else
      warn "GitHub 上的 main 有这个包里没有的提交，没有改动 main；请在 GitHub 上开 PR 把 $BRANCH 合并到 main"
    fi
  fi
fi

step "9/$STEPS 完成"
cat <<DONE
    发布包：$PACKAGE
    分支：$BRANCH（${NEW:0:7}），原来所在：$PREVIOUS
    本地镜像：$IMAGE_RESULT
    Docker Hub：$PUBLISHED
    GitHub：$GITHUB_RESULT
    日志：$LOG_DIR
DONE
[ "$PREVIOUS" != "$BRANCH" ] && printf '    切回原来的分支：git switch %s\n' "$PREVIOUS"
if [ "$PUSHED" = "1" ]; then
  cat <<DONE

    在 QNAP 上部署：Container Station → 创建 → 创建应用程序，名称填 qnap-monitoring，
    粘贴仓库里的 docker-compose.yml，改好 NAS_IP、SNMP_COMMUNITY 和 TZ 即可。
    首次登录的随机密码在容器日志里，或数据目录的 initial-admin-password.txt。

    别忘了更新 Docker Hub 页面上的概览（推送镜像不会改它）：内容在仓库的 DOCKERHUB.md。
DONE
fi
