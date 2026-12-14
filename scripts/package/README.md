# Codespace package

`apply.sh` is the script shipped inside each package zip (with a git bundle of
the `v11-alpha1-integration` branch, `README.txt` and `SHA256SUMS`). In the
Codespace it:

1. checks the package files, that Docker works and, when publishing, that the
   user has already run `docker login` (it never reads or asks for credentials);
2. finds the QNAP Monitoring repository (by its first commit) and fast-forwards
   or creates the branch from the bundle without touching other branches;
3. runs the project validation, the i18n catalogue check and the backend tests;
4. installs, tests and builds the frontend;
5. builds a local image and starts it once (health, version, home page, PWA
   manifest, first-start password);
6. builds `linux/amd64` + `linux/arm64` with buildx and pushes
   `milesxia/qnap-monitoring:VERSION` and `:latest`, then reads the pushed
   manifest back to confirm both platforms, and tags the commit;
7. pushes the branch and the `vVERSION` tag to GitHub (`origin`) and moves
   `main` forward when that is a fast-forward; otherwise it leaves `main`
   alone and says to open a pull request. Nothing is ever force-pushed.

`--no-github` skips step 7; `--no-push` stops after step 5; `--skip-image`
stops after step 4.

Build a package:

    git bundle create qm-v11.bundle v11-alpha1-integration
    sha256sum qm-v11.bundle apply.sh README.txt > SHA256SUMS
    zip -X qm-v11-NAME.zip qm-v11.bundle apply.sh README.txt SHA256SUMS

Update PACKAGE and VERSION in apply.sh for each package; VERSION must match
`app/config.py`, `frontend/package.json`, the compose image tag and the
Dockerfile, which `scripts/validate_project.py` already checks.

After publishing, update the Docker Hub page by hand (pushing images does not
change it): Repository → General → edit the overview and paste `DOCKERHUB.md`;
short description:

    威联通 NAS 看板：硬件监控、服务桌面、Docker 管理 | QNAP NAS dashboard, service desktop & Docker manager
