# Codespace package

`apply.sh` is the script shipped inside each package zip (with a git bundle of
the `v11-alpha1-integration` branch, `README.txt` and `SHA256SUMS`). In the
Codespace it finds the QNAP Monitoring repository (by its first commit),
fast-forwards or creates the branch from the bundle without touching other
branches, runs the backend and frontend tests, builds the frontend, builds a
local image and starts it once as a smoke test. It never pushes.

Build a package:

    git bundle create qm-v11.bundle v11-alpha1-integration
    sha256sum qm-v11.bundle apply.sh README.txt > SHA256SUMS
    zip -X qm-v11-preview-N.zip qm-v11.bundle apply.sh README.txt SHA256SUMS

Update PACKAGE / IMAGE in apply.sh for each package. The final release
package still needs a publish mode: docker buildx for linux/amd64 and
linux/arm64, pushing milesxia/qnap-monitoring:11.0.0-alpha.1 and :latest
after the user's own `docker login` (never handle their credentials).
