"""Versioned application images for the existing StoreOps Compose project."""
import argparse
import json
import re
import secrets
import sys

if __package__:
    from . import store_backup as backup
    from .monitor_phase19c import exclusive, save
else:
    import store_backup as backup
    from monitor_phase19c import exclusive, save

STATE = backup.ROOT / "data/releases"
COMPOSE = backup.COMPOSE


def invoke(*args, timeout=300):
    return backup.docker(list(args), timeout=timeout)


class Release:
    def __init__(self, compose, state, vault):
        self.compose = compose
        self.state = state
        self.vault = vault
        self.tags = []

    def current_image(self):
        container = invoke(*self.compose, "ps", "-q", "app")
        if not re.fullmatch("[0-9a-f]{12,64}", container):
            raise RuntimeError("expected a running app")
        image = invoke("docker", "inspect", "--format", "{{.Image}}", container)
        if not re.fullmatch("sha256:[0-9a-f]{64}", image):
            raise RuntimeError("missing image id")
        return image


    def ensure_ready(self):
        # Also check releases that predate the Compose health check.
        invoke(*self.compose, "exec", "-T", "app", "python", "-c",
               "import urllib.request,sys; sys.exit(urllib.request.urlopen("
               "'http://127.0.0.1:8000/readyz',timeout=5).status != 204)", timeout=15)


    def switch(self, tag):
        if not re.fullmatch(r"storeops-local:(previous|candidate)-[0-9a-f]{16}", tag):
            raise ValueError("invalid release")
        expected = invoke("docker", "image", "inspect", "--format", "{{.Id}}", tag)
        overlay = self.state/"image.json"
        save(overlay, json.dumps({"services":{"app":{"image":tag}}}))
        invoke(*self.compose, "-f", str(overlay), "up", "-d", "--wait", "--wait-timeout", "180",
               "--no-deps", "--no-build", "--pull", "never", "app")
        if self.current_image() != expected:
            raise RuntimeError("unexpected image")
        self.ensure_ready()


    def deploy(self):
        self.ensure_ready()
        previous = self.current_image()
        key = secrets.token_hex(8)
        old = "storeops-local:previous-" + key
        new = "storeops-local:candidate-" + key
        invoke("docker", "image", "tag", previous, old)
        self.tags.append(old)
        # Build and verify the backup before touching the running app.
        overlay = self.state/"build.json"
        save(overlay, json.dumps({"services":{"app":{"image":new}}}))
        invoke(*self.compose, "-f", str(overlay), "build", "app", timeout=1200)
        self.tags.append(new)
        snapshot = backup.create("mysql", compose=self.compose, vault=self.vault)
        if self.current_image() != previous:
            raise RuntimeError("concurrent deployment")
        save(self.state/"rollback.json", json.dumps(dict(tag=old, image=previous, backup=snapshot.name)))
        try:
            self.switch(new)
        except (Exception, KeyboardInterrupt):
            print("发布检查未通过，尝试恢复上一个应用镜像。", file=sys.stderr)
            self.switch(old)
            print("上一版本已恢复并通过就绪检查。", file=sys.stderr)
            raise
        print("应用发布成功", new, "回滚点", old, "备份", snapshot.name)


    def rollback(self):
        record = json.loads((self.state/"rollback.json").read_text(encoding="utf8"))
        tag = record["tag"]
        if not re.fullmatch("storeops-local:previous-[0-9a-f]{16}", tag):
            raise ValueError("unexpected previous tag")
        if invoke("docker", "image", "inspect", "--format", "{{.Id}}", tag) != record["image"]:
            raise RuntimeError("previous image has changed")
        self.switch(tag)
        print("应用已回滚，数据库保持原状", tag)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["deploy", "rollback", "health"])
    args = parser.parse_args()
    try:
        release = Release(COMPOSE, STATE, backup.VAULT)
        with exclusive(STATE):
            if args.action == "deploy":
                release.deploy()
            elif args.action == "rollback":
                release.rollback()
            else:
                release.ensure_ready()
                print("应用、数据库及缓存就绪", release.current_image())
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print("操作未完成，请核对 Docker、备份和当前应用状态", type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
