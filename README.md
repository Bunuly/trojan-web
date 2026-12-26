# Trojan Web 单次登录修补版

## 一键更新

```bash
curl -fsSL https://raw.githubusercontent.com/Bunuly/trojan-web/main/deploy/update.sh | bash
```

在已安装面板的服务器上执行，首次迁移和以后更新都用这一条。脚本会下载最新的 `main` 源码，按需通过 apt 安装缺少的 Go 和 Nginx，执行检查、构建、备份和更新，最后清理临时目录。无需 Git、GitHub 账号或 SSH 密钥。

适用于已有管理员的 Debian 12/13 服务器。需要 Bash、curl、tar、Python 3.9+ 及 root 或 sudo 权限。继续使用本机原有账号、数据和客户端配置。更新时管理页会短暂停用，请保留终端输出的备份路径及回退命令。多域名证书可将命令末尾的 `bash` 换成 `bash -s -- --domain panel.example.com --install-deps`，并填入自己的域名。仅预检时换成 `bash -s -- --check`。

**已有反向代理的服务器**：脚本会识别由 systemd 启动的本机面板（回环地址 8080 或 18080），沿用当前程序路径和端口。8080 模式保留现有代理，无需安装 Nginx。18080 模式继续检查 Nginx 的 HTTPS 8443 入口。

**订阅链接**：客户端使用订阅令牌，无需在浏览器登录。通过 8443 打开面板时，新复制的订阅地址会带上 8443。已有的 Sub-Store 源地址保存在 Sub-Store 内，更新程序不会改写。若 443 返回 404，请核对源链接的 HTTPS 端口。更新后脚本会用无效令牌检查订阅接口，并确认未登录时管理接口返回 401。检查失败会触发程序回退。

适用于已经运行 **Jrohy/trojan v2.15.3**、已有管理员账号的服务器。更新范围是管理面板和入口配置。客户端继续连接原来的 443 端口，管理员访问 `https://面板域名:8443/`，用 `admin` 和**目标机器自己的管理员密码**登录一次。

基于 [Jrohy/trojan v2.15.3](https://github.com/Jrohy/trojan/tree/b7a7054a3a2cff35805c6f7afaafa502973e0873)，保留 [GPL-3.0 许可证](LICENSE)。`web/templates/` 包含从对应版本提取并适配的前端资源，构建时直接嵌入 Go 程序。仓库只提供修补程序和部署示例。各机器的数据库、密码、域名、证书和密钥由各自维护。

## 已有源码时更新

**已有本仓库源码**，在仓库根目录执行：

```sh
git pull --ff-only https://github.com/Bunuly/trojan-web.git main && sudo python3 deploy/update.py
```

**第一次在其他服务器上使用**，直接通过 HTTPS 克隆公开仓库、安装缺少的依赖并更新面板：

```sh
git clone https://github.com/Bunuly/trojan-web.git && cd trojan-web && sudo python3 deploy/update.py --install-deps
```

如果使用源码压缩包，解压后在源码根目录执行 `sudo python3 deploy/update.py --install-deps`。后续更新需重新下载压缩包。用 root 登录时可省略 `sudo`。

| 想做的事 | 在仓库根目录运行 |
| --- | --- |
| 先检查安装方式、端口、管理员状态和证书 | `sudo python3 deploy/update.py --check` |
| 证书有多个域名或通配符 | `sudo python3 deploy/update.py --domain panel.example.com` |
| 允许 apt 安装缺失的 Nginx 和 Go | `sudo python3 deploy/update.py --install-deps` |
| 回退上次程序和入口配置 | `sudo python3 deploy/update.py --rollback /var/backups/trojan-web/update-实际目录名` |

**适用范围**：Debian 12/13、systemd、Python 3.9+、curl、openssl、ss 和满足 `go.mod` 要求的 Go。已在 Debian 13 的现有修补版上做过只读检查。依赖下载需要网络，构建和备份至少预留 1 GiB 空间。面板域名须已解析到本机，有效的证书与私钥来自本机 Trojan 配置。请在服务商防火墙和本机防火墙按需放行 TCP 8443，脚本不会修改防火墙。

- **首次迁移**支持原版 `trojan-web.service` 以 `trojan web` 直接监听 80，客户端服务在 443 回落到本机 80。脚本使用本机证书生成 8443 站点，把旧管理程序切换到仅回环可见的修补版。Nginx 的发行版默认站点链接会被备份并停用。发现其他站点、自定义启动参数、未初始化管理员或端口冲突时会停止，请改用下方手工步骤。使用受支持的 acme.sh 独占端口验证时会切换到 Webroot，请核对现有续期任务和证书重载钩子。
- **后续更新**识别已使用本仓库路径、回环端口 18080 和 Nginx 8443 的服务器。只替换面板二进制，保留各机的站点和 systemd 设置。相同构建通过检查后跳过重启。若仓库中的代理模板发生变化，请单独核对配置差异。
- **数据保留**：沿用本机管理员、LevelDB 和 MariaDB。脚本不导入 SQL、不重建用户、不改客户端配置、不主动重启 443 服务。切换时管理页会短暂不可用，需重新登录。订阅链接含用户凭据，请妥善保管。
- **备份与验收**：构建和测试完成后再停面板，备份本机管理数据、客户端配置和本次涉及的程序、配置。检查管理员状态、注册入口封禁、匿名访问限制、证书、客户端服务进程和配置文件校验值。切换失败自动尝试回退；恢复仅针对程序和入口配置，避免把业务数据覆盖为旧快照。备份目录仅 root 可读，包含敏感配置，另行做好数据库和异机备份。
- **失败处理**：记录输出的备份目录，查看 `journalctl -u trojan-web -u nginx -n 50`。若中途断电、强制结束或自动回退失败，检查备份后执行上表中的回退命令。旧面板重新暴露前务必限制管理端口访问。回退不卸载 apt 依赖。

成功后访问脚本输出的 `https://你的域名:8443/`，用该机原来的 `admin` 登录，确认用户、流量、退出和原客户端均正常。健康检查不需要管理员密码，无法代替真实账号的登录验收。

---

## 修复内容

- 移除公开注册路由，Nginx 也拒绝访问 `/auth/register`。已登录管理员才能修改自己的密码。参见 [CVE-2024-55215](https://www.cve.org/CVERecord?id=CVE-2024-55215)。
- 登录成功后同时签发 JWT 和安全会话 Cookie，管理接口同时检查两者。退出后旧会话失效，重启面板后需要重新登录。原 `/entry` 会跳回登录首页。
- 面板默认监听 `127.0.0.1:18080`，也支持显式指定回环端口 8080。Nginx 在 8443 提供 HTTPS、登录限速和 WebSocket 转发。前端的 `X-Panel-Authorization` 由反向代理转换为后端使用的认证头，部署时要同步安装代理片段。
- 公网 80 只提供静态页和证书验证。443 的普通网页回落到该静态页，无法通过旧入口访问管理界面。

## 1. 更新前检查

**首次接入顺序**：核对管理员数据 → 构建并测试 → 配置反向代理 → 切换面板 → 验证客户端。

以下示例适用于 Debian 13、systemd 和 Nginx。先确认 SSH 可用，并在有维护窗口时切换。以 root 执行服务器上的安装命令。

```sh
systemctl cat trojan-web
systemctl cat trojan
ss -lntp
crontab -l
```

1. 确认原管理员可登录，备份本机的 MariaDB、`/var/lib/trojan-manager`、服务配置、证书及定时任务。复制 LevelDB 目录前先停止 `trojan-web`。缺少管理员数据的机器需要先在本机安全恢复原管理员记录，再开放公网入口。
2. 确认客户端服务使用 443，网页回落目标是本机 80，且客户端流量不经过管理面板。依赖旧公网订阅链接的场景需单独核验，订阅接口独立校验链接内的用户凭据。
3. 准备域名、有效证书和私钥。只开放所需的 SSH、80、443 和 8443，18080 仅供本机使用。已有 Nginx 站点时，合并现有 80 端口配置，避免重复的 `default_server`、`map` 或限速区。
4. 检查证书续期方式。示例使用 `/var/www/acme` 作为 HTTP-01 验证根目录。原先使用独占 80 端口的 standalone 模式时，应先调整续期任务并验证。证书更新后重载 Nginx，并让客户端服务重新读取证书。

## 2. 获取与构建

公开仓库可通过 HTTPS 匿名克隆。已验证 Go 1.24.4、Linux amd64。首次构建需要获取 Go 依赖，浏览器端的部分库仍从外部 CDN 加载。

```sh
git clone https://github.com/Bunuly/trojan-web.git
cd trojan-web
git rev-parse HEAD
go mod download
go mod verify
go test -mod=readonly ./web
go build -mod=readonly -buildvcs=false -ldflags '-s -w -X trojan/trojan.MVersion=v2.15.3-local.4' -o trojan-panel .
sha256sum trojan-panel
```

若在其他机器构建，将 `trojan-panel` 和 `deploy/` 一起传到目标机的工作目录，核对文件校验值。不同架构需要分别编译。保留原来的 `/usr/local/bin/trojan` 管理工具。

## 3. 首次切换

在目标机工作目录执行，下面两段命令共用同一个 shell 中的 `backup` 变量。先将 [Nginx 配置](deploy/panel.conf.example) 中所有 `panel.example.com` 和两处证书路径替换为本机实际值。确认 [代理片段](deploy/panel-proxy.inc) 与 [systemd 覆盖配置](deploy/panel.conf) 的端口一致。示例假设 Nginx 已安装且加载 `/etc/nginx/conf.d/*.conf`。

```sh
set -eu
backup=$(mktemp -d /root/panel-backup.XXXXXX)
echo "$backup"
systemctl cat trojan-web > "$backup/service.txt"
cp -a /etc/nginx "$backup/nginx"
if test -d /etc/systemd/system/trojan-web.service.d; then
  cp -a /etc/systemd/system/trojan-web.service.d "$backup/"
fi
if test -f /usr/local/libexec/trojan-panel; then
  cp -a /usr/local/libexec/trojan-panel "$backup/"
fi
cp deploy/panel.conf.example "$backup/site.conf"
editor "$backup/site.conf"
```

确认配置已填好。先处理现有 80 端口站点冲突，同一站点只保留一份。下列命令会短暂停止网页后台，保留客户端进程和数据库。

```sh
set -eu
if grep -q 'panel.example.com' "$backup/site.conf"; then
  echo '请先填写自己的域名与证书路径'
  exit 1
fi
install -d /usr/local/libexec /etc/systemd/system/trojan-web.service.d
install -m 755 trojan-panel /usr/local/libexec/trojan-panel.next
install -m 644 deploy/panel-proxy.inc /etc/nginx/panel-proxy.inc
install -m 644 "$backup/site.conf" /etc/nginx/conf.d/trojan-panel.conf
nginx -t
systemctl stop trojan-web
cp -a /var/lib/trojan-manager "$backup/"
mv /usr/local/libexec/trojan-panel.next /usr/local/libexec/trojan-panel
install -m 644 deploy/panel.conf /etc/systemd/system/trojan-web.service.d/panel.conf
systemctl daemon-reload
systemctl enable nginx trojan-web
systemctl restart nginx
systemctl start trojan-web
```

## 4. 验收与后续同步

```sh
systemctl is-active nginx trojan-web trojan
ss -lntp | grep -E ':(80|443|8443|18080) '
curl -sS -o /dev/null -w '%{http_code}\n' https://panel.example.com:8443/auth/register
curl -sS -o /dev/null -w '%{http_code}\n' https://panel.example.com:8443/auth/loginUser
```

把上面的域名换成自己的。预期注册路径返回 404，未登录的身份查询返回 401，18080 仅监听回环地址。用浏览器无痕窗口验证单次登录、刷新、退出，再用现有客户端验证 443。80 和 443 的普通网页请求不应显示管理登录页。

后续更新在干净的工作目录执行 `git pull --ff-only https://github.com/Bunuly/trojan-web.git main`，查看 `git diff ORIG_HEAD HEAD -- deploy/ README.md`，按第 2 节重新构建。保留各台机器的证书路径、域名和本地配置。仅程序更新时，备份旧二进制后执行：

```sh
set -eu
backup=$(mktemp -d /root/panel-update.XXXXXX)
echo "$backup"
cp -a /usr/local/libexec/trojan-panel "$backup/"
install -m 755 trojan-panel /usr/local/libexec/trojan-panel.next
mv /usr/local/libexec/trojan-panel.next /usr/local/libexec/trojan-panel
systemctl restart trojan-web
systemctl is-active trojan-web
```

**回退**：程序更新失败时，从刚才的备份目录恢复上一份已修补的二进制并重启 `trojan-web`。首次迁移失败时，先保持公网管理入口关闭，按备份还原对应的 Nginx 和 systemd 配置，执行 `nginx -t` 和 `systemctl daemon-reload`。旧版存在注册漏洞，恢复期间应保持公网隔离。仅更换程序无需覆盖数据库。

不要使用上游一键升级脚本覆盖修补版。仓库中的 `asset/` 供原项目编译时嵌入资源使用。
