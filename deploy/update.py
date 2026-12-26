#!/usr/bin/env python3
"""原机更新 trojan-web。只替换面板，不执行上游安装器。"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
DEPLOY = REPO / "deploy"
SERVICE = "trojan-web.service"
PANEL = Path("/usr/local/libexec/trojan-panel")
UNIT = Path("/etc/systemd/system/trojan-web.service.d/panel.conf")
SITE = Path("/etc/nginx/conf.d/trojan-panel.conf")
PROXY = Path("/etc/nginx/panel-proxy.inc")
DEFAULT = Path("/etc/nginx/sites-enabled/default")
DATA = Path("/var/lib/trojan-manager")
CONFIG = Path("/usr/local/etc/trojan/config.json")
BACKUPS = Path("/var/backups/trojan-web")
ACME_ROOT = "/var/www/acme"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, **kw):
    return subprocess.run([str(x) for x in args], check=True, **kw)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def active(name):
    return subprocess.run(["systemctl", "is-active", "--quiet", name]).returncode == 0


def digest(path):
    with path.open("rb") as f:
        checksum = hashlib.sha256()
        for block in iter(lambda: f.read(65536), b""):
            checksum.update(block)
        return checksum.hexdigest()


def request(url, domain=None):
    args = ["curl", "-sS", "--noproxy", "*", "--max-time", "5",
            "-o", "/dev/null", "-w", "%{http_code}"]
    if domain:
        args += ["--resolve", f"{domain}:8443:127.0.0.1"]
    return output(*args, url)


def listener(port):
    return output("ss", "-H", "-lntp", "sport", "=", f":{port}").splitlines()


def check_admin(port):
    raw = output("curl", "--noproxy", "*", "--max-time", "5", "-fsS",
                 f"http://127.0.0.1:{port}/auth/check")
    code = json.loads(raw).get("code")
    require(code == 200, f"管理员检查返回 {code}，请先确认该机已有可用的 admin 账号。")


def certificate(config, domain):
    cert = Path(config["ssl"]["cert"])
    key = Path(config["ssl"]["key"])
    for path in (cert, key):
        require(re.fullmatch(r"/[a-zA-Z0-9._/-]+", str(path)) and path.is_file(),
                "证书或私钥路径无效，请检查本机配置。")
    if not domain:
        names = set(re.findall(r"DNS:([^,\s]+)", output(
            "openssl", "x509", "-in", cert, "-noout", "-ext", "subjectAltName")))
        require(len(names) == 1, "证书包含多个域名，请加 --domain 指定管理域名。")
        domain = names.pop()
    domain = domain.lower()
    require(len(domain) <= 253 and "." in domain and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in domain.split(".")), "请用 --domain 指定有效的完整域名。")
    run("openssl", "x509", "-in", cert, "-noout", "-checkend", "0", stdout=subprocess.DEVNULL)
    require("does match certificate" in output("openssl", "x509", "-in", cert, "-noout", "-checkhost", domain),
            "证书与管理域名不匹配。")
    return domain, cert, key


class Panel(NamedTuple):
    binary: Path
    port: int


def panel_path(path):
    return path == PANEL or (path.parent == PANEL.parent and
                             re.fullmatch(r"trojan-web[.][A-Za-z0-9_-]+", path.name) is not None)


def existing_panel(pid, binary, argv):
    # 保留已部署的服务命令和代理，只更新 systemd 正在运行的程序。
    require(panel_path(binary) and binary.stat().st_uid == 0 and not binary.stat().st_mode & 0o022,
            "面板路径或程序权限异常。")
    port = 18080
    if binary != PANEL:
        require(argv[-1] in (b"8080", b"18080") and
                argv == [os.fsencode(binary), b"web", b"--host", b"127.0.0.1", b"--port", argv[-1]],
                "自定义面板启动参数不匹配。")
        port = int(argv[-1])
    ports = listener(port)
    require(len(ports) == 1 and f"127.0.0.1:{port}" in ports[0] and f"pid={pid}," in ports[0],
            "面板未独占指定的回环端口。")
    check_admin(port)
    return Panel(binary, port)


def preflight(domain):
    require(not PANEL.is_symlink() and not DATA.is_symlink(), "面板或数据目录为软链接，请手工检查。")
    require(active(SERVICE) and active("trojan"), "请确认 trojan-web 和 trojan 都已启动。")
    require((DATA / "CURRENT").is_file(), "缺少面板 LevelDB，已停止。")
    config = json.loads(CONFIG.read_text())
    require(config.get("local_port") == 443 and config.get("remote_port") == 80
            and config.get("remote_addr") in ("localhost", "127.0.0.1"),
            "只支持 443 客户端服务回落到本机 80 的配置。")
    pid = output("systemctl", "show", SERVICE, "-p", "MainPID", "--value")
    require(int(pid) > 1, "面板进程未就绪。")
    binary = Path(f"/proc/{pid}/exe").resolve(strict=True)
    argv = Path(f"/proc/{pid}/cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    if panel_path(binary):
        panel = existing_panel(pid, binary, argv)
        if panel.port == 8080:
            return None, None, None, panel
        domain, _, _ = certificate(config, domain)
        require(active("nginx") and request(f"https://{domain}:8443/auth/check", domain) == "200",
                "现有 HTTPS 入口异常，先检查域名和 Nginx。")
        return domain, None, None, panel
    domain, cert, key = certificate(config, domain)
    require(not listener(18080), "18080 已被占用。")
    old_ports = listener(80)
    require(argv[1:] == [b"web"], "原面板包含自定义启动参数，请先核对现有 systemd 配置。")
    require(binary.name == "trojan" and old_ports and all(f"pid={pid}," in line for line in old_ports)
            and not listener(8443), "端口或旧版面板不符合原版直连布局。")
    require(not UNIT.exists() and not SITE.exists() and not PROXY.exists() and not PANEL.exists(),
            "发现已有部署文件，保留现场，请检查是否存在上一次未完成的迁移。")
    check_admin(80)
    require(not any(p.is_symlink() for p in (SITE, PROXY, UNIT)), "发现自定义配置链接，请先检查。")
    require(not active("nginx"), "已有其他 Nginx 站点，请手动合并代理配置。")
    validate_sites()
    acme = renewal(cert)
    template = (DEPLOY / "panel.conf.example").read_text()
    site = re.sub(r"(?m)^    ssl_certificate .*;$", f"    ssl_certificate {cert};", template)
    site = re.sub(r"(?m)^    ssl_certificate_key .*;$", f"    ssl_certificate_key {key};", site)
    return domain, site.replace("panel.example.com", domain), acme, Panel(PANEL, 18080)


def validate_sites():
    for folder in (Path("/etc/nginx/conf.d"), Path("/etc/nginx/sites-enabled")):
        for path in folder.glob("*"):
            if path == DEFAULT and path.is_symlink() and path.resolve() == Path("/etc/nginx/sites-available/default"):
                continue
            raise RuntimeError("检测到自定义 Nginx 站点，请手动合并：" + str(path))


def renewal(cert):
    conf = cert.parent / (cert.parent.name.removesuffix("_ecc") + ".conf")
    if ".acme.sh" not in cert.parts:
        return None
    require(conf.is_file(), "无法识别 acme.sh 续期配置，请先检查证书目录。")
    text = conf.read_text()
    if "Le_Webroot='no'" in text:
        require(not conf.is_symlink(), "acme.sh 配置为软链接，请手工检查。")
        return conf
    require("Le_Webroot='" + ACME_ROOT + "'" in text or "Le_Webroot='dns_" in text,
            "自定义 ACME 验证方式，请先核对域名续期设置。")
    return None


def install_deps(allow, need_nginx):
    missing = []
    for name, pkg in (("nginx", "nginx"), ("go", "golang-go")):
        if (name != "nginx" or need_nginx) and not shutil.which(name):
            missing.append(pkg)
    if not missing:
        return
    print("缺少依赖：", " ".join(missing), flush=True)
    require(allow and shutil.which("apt-get"), "请安装上述依赖，或在 Debian 上加 --install-deps。")
    run("apt-get", "update")
    run("apt-get", "install", "-y", "--no-remove", "--no-install-recommends", *missing,
        env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))


def build(target):
    env = dict(os.environ, GOMAXPROCS="2", GOMEMLIMIT="180MiB", GOWORK="off", CGO_ENABLED="0")
    for args in (["mod", "download"], ["mod", "verify"], ["test", "-p", "2", "-mod=readonly", "./web"],
                 ["build", "-p", "2", "-mod=readonly", "-trimpath", "-buildvcs=false",
                  "-ldflags", "-s -w", "-o", target, "."]):
        run("go", *args, cwd=REPO, env=env)


def atomic(path, source, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as dst, source.open("rb") as src:
            shutil.copyfileobj(src, dst)
            os.fchmod(dst.fileno(), mode)
            os.fsync(dst.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def check_subscription(base, domain=None):
    url = base + "trojan/user/subscribe?token=probe"
    args = ["curl", "--noproxy", "*", "--max-time", "5", "-fsS", "-w", "\n%{http_code}"]
    if domain:
        args += ["--resolve", f"{domain}:8443:127.0.0.1"]
    require(output(*args, url) == "token is error\n200", "订阅未进入令牌校验或错误接受了无效令牌。")


def verify(domain, panel):
    pid = output("systemctl", "show", SERVICE, "-p", "MainPID", "--value")
    require(Path(f"/proc/{pid}/exe").resolve() == panel.binary, "实际运行的程序与更新目标不符。")
    check_admin(panel.port)
    require(active(SERVICE) and active("trojan"), "服务状态异常。")
    ports = listener(panel.port)
    require(len(ports) == 1 and f"127.0.0.1:{panel.port}" in ports[0] and
            f"pid={pid}," in ports[0], "后台监听地址异常。")
    local = f"http://127.0.0.1:{panel.port}/"
    check_subscription(local)
    require(request(local + "auth/loginUser") == "401", "管理接口未要求登录。")
    if panel.port == 8080:
        return
    require(active("nginx"), "Nginx 未运行。")
    base = f"https://{domain}:8443/"
    check_subscription(base, domain)
    for path, status in (("", "200"), ("auth/check", "200"), ("auth/register", "404"),
                         ("auth/loginUser", "401")):
        require(request(base + path, domain) == status, "管理入口检查失败：" + path)
    require(request("http://127.0.0.1/auth/check") == "404", "80 端口仍开放旧面板。")


def wait_ready(domain, panel):
    for attempt in range(15):
        try:
            verify(domain, panel)
            return
        except (RuntimeError, subprocess.CalledProcessError):
            if attempt == 14:
                raise
            time.sleep(1)

def save_state(folder, paths):
    state = {
        "nginx_active": active("nginx"),
        "nginx_enabled": subprocess.run(
            ["systemctl", "is-enabled", "--quiet", "nginx"]).returncode == 0,
        "files": {},
    }
    for path in paths:
        if path.is_symlink():
            require(path == DEFAULT, f"不替换符号链接：{path}")
            state["files"][str(path)] = {"link": os.readlink(path)}
        elif path.exists():
            require(path.is_file(), f"无法备份：{path}")
            shutil.copy2(path, folder / path.name)
            state["files"][str(path)] = {"copy": path.name}
        else:
            state["files"][str(path)] = {}
    (folder / "state.json").write_text(json.dumps(state))
    return state


def restore(folder):
    state = json.loads((folder / "state.json").read_text())
    files = state["files"]
    require(any(panel_path(Path(name)) for name in files), "未找到有效备份。")
    for name, item in files.items():
        if "copy" in item:
            require((folder / item["copy"]).is_file(), "备份不完整，无法恢复：" + name)
    run("systemctl", "stop", SERVICE)
    if str(SITE) in files:
        run("systemctl", "stop", "nginx")
    for name, item in files.items():
        path = Path(name)
        if "copy" in item:
            original = folder / item["copy"]
            atomic(path, original, original.stat().st_mode & 0o777)
        else:
            path.unlink(missing_ok=True)
            if "link" in item:
                path.symlink_to(item["link"])
    run("systemctl", "daemon-reload")
    if str(SITE) in files:
        run("systemctl", "enable" if state["nginx_enabled"] else "disable", "nginx")
        if state["nginx_active"]:
            run("systemctl", "start", "nginx")
    run("systemctl", "start", SERVICE)
    require(active(SERVICE), "回退后面板启动失败，请检查 systemctl status trojan-web。")
    print("已回退面板程序与配置。若原程序有漏洞，请限制旧面板的公网访问。")


def update(args, domain, site, acme, panel, tmp):
    install_deps(args.install_deps, panel.port == 18080)
    require((DEPLOY / "panel.conf").is_file() and (DEPLOY / "panel-proxy.inc").is_file(),
            "请从完整仓库运行更新脚本。")
    if site:
        validate_sites()
        require(not active("nginx"), "Nginx 已经启动，需先核对现有站点。")
    candidate = tmp / "trojan-panel"
    print("开始构建和测试，原面板仍在运行。", flush=True)
    build(candidate)
    require(preflight(domain) == (domain, site, acme, panel), "构建期间配置发生变化，停止更新。")
    if not site and digest(panel.binary) == digest(candidate):
        verify(domain, panel)
        print("当前版本一致且验收通过，无需重启。")
        return

    folder = Path(tempfile.mkdtemp(prefix="update-", dir=BACKUPS))
    print("本机备份目录：", folder, flush=True)
    paths = [panel.binary]
    if site:
        paths += [SITE, PROXY, DEFAULT, UNIT]
        if acme:
            paths.append(acme)
        require("panel.example.com" not in site and f"server_name {domain};" in site
                and f"$host != {domain}" in site and "location = /auth/register" in site,
                "Nginx 示例与脚本不匹配，停止安装。")
        (folder / "site.new").write_text(site)
        unit = (DEPLOY / "panel.conf").read_text()
        if acme:
            # 兼容旧版续期任务在执行 acme.sh 后启动面板的顺序。
            unit += "\nExecStartPost=/usr/bin/systemctl --no-block reload nginx.service\n"
        (folder / "unit.new").write_text(unit)
    # 临时下载的源码会在更新结束时移除，保留本次更新对应的回退脚本。
    shutil.copy2(Path(__file__).resolve(), folder / "update.py")
    save_state(folder, paths)
    shutil.copy2(CONFIG, folder / "config.json")
    (folder / "service.txt").write_text(output("systemctl", "cat", SERVICE))
    config_hash = digest(CONFIG)
    before_pid = output("systemctl", "show", "trojan", "-p", "MainPID", "--value")
    try:
        if site:
            atomic(PROXY, DEPLOY / "panel-proxy.inc", 0o644)
            atomic(SITE, folder / "site.new", 0o644)
            DEFAULT.unlink(missing_ok=True)
            run("nginx", "-t")
        run("systemctl", "stop", SERVICE)
        require(not active(SERVICE), "旧面板未停止。")
        shutil.copytree(DATA, folder / "manager", symlinks=True)
        atomic(panel.binary, candidate, 0o755)
        if site:
            atomic(UNIT, folder / "unit.new", 0o644)
            if acme:
                new = (folder / "acme.new")
                new.write_text(acme.read_text().replace("Le_Webroot='no'", f"Le_Webroot='{ACME_ROOT}'"))
                atomic(acme, new, 0o600)
            run("systemctl", "daemon-reload")
            run("systemctl", "enable", "--now", "nginx")
        run("systemctl", "start", SERVICE)
        wait_ready(domain, panel)
        require(config_hash == digest(CONFIG), "客户端配置在更新期间发生变化。")
        require(before_pid == output("systemctl", "show", "trojan", "-p", "MainPID", "--value"),
                "客户端服务在更新期间发生重启。")
    except BaseException:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        print("切换失败，正在回退本次部署。", file=sys.stderr)
        restore(folder)
        raise
    print("面板更新成功，保留现有 8080 代理入口。" if panel.port == 8080
          else f"更新成功：https://{domain}:8443/   请用本机原 admin 密码登录。")
    print(f"手动回退：sudo python3 {folder}/update.py --rollback {folder}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", help="现有证书对应的管理域名")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="仅检查当前安装布局")
    mode.add_argument("--rollback", type=Path, help="恢复指定目录内的程序和配置")
    mode.add_argument("--install-deps", action="store_true", help="允许 apt 安装缺少的 Go 和 Nginx")
    args = parser.parse_args()
    require(os.geteuid() == 0, "请用 sudo 或 root 运行。")
    require(sys.version_info >= (3, 9), "需要 Python 3.9 或更高版本。")
    os.umask(0o077)
    os.environ["PATH"] = "/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    os.environ["LC_ALL"] = "C"
    if not args.check:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        BACKUPS.mkdir(parents=True, exist_ok=True)
        require(BACKUPS.is_dir() and not BACKUPS.is_symlink() and BACKUPS.stat().st_uid == 0
                and not BACKUPS.stat().st_mode & 0o077, "备份根目录必须归 root 且仅 root 可读写。")
        lock = (BACKUPS / ".lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if args.rollback:
        folder = args.rollback.resolve(strict=True)
        require(folder.parent == BACKUPS and folder.name.startswith("update-"),
                "请使用本脚本打印的备份目录。")
        restore(folder)
        return
    domain, site, acme, panel = preflight(args.domain)
    print("面板端口：", panel.port, "管理域名：", domain or "沿用现有代理", "模式：", "首次迁移" if site else "原机更新")
    if acme:
        print("将把 acme.sh 独占 80 的验证方式切到", ACME_ROOT)
    if args.check:
        print("安装布局检查通过。缺少的构建依赖：",
              [s for s in (("go", "nginx") if panel.port == 18080 else ("go",)) if not shutil.which(s)] or "无")
        return
    require(shutil.disk_usage(BACKUPS).free > 1024**3, "请至少预留 1 GiB 空间用于构建和备份。")
    with tempfile.TemporaryDirectory(dir=BACKUPS) as tmp:
        update(args, domain, site, acme, panel, Path(tmp))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print("更新中止：", error, file=sys.stderr)
        sys.exit(1)
