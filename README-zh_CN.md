# vmcontacts

`vmcontacts` 像通讯录管理联系人一样管理远程主机。它是一个使用 wxPython 编写的 Python 桌面程序。

![vmcontacts 图标视图](docs/screenshots/main.png)

## 功能

- 支持继承默认设置的多级分组，以及标签、收藏、最近使用和智能分组。
- 带实时状态、公网 IP 和 GeoIP 地区的图标视图与列表视图。
- 支持 SSH、RDP、VNC、TigerVNC、SPICE、Docker exec、网页控制台和自定义命令端点。
- 可通过 SSH 跳板机以及 HTTP 或 SOCKS5 代理连接。
- 自定义图标、描述和元数据。
- 从 AWS EC2、阿里云 ECS、Google Cloud、Docker、Proxmox VE 和 OpenStack 导入并同步主机，并支持电源控制。
- 云主机和客户机导入会保留全部地址，可在联系人编辑器中选择默认 IP。
- 自适应状态监控、在线率历史和通知。
- 可选的连接日志，记录端点、路由、时间和退出状态。
- 带目录树、面包屑导航、列表和网格视图的 SFTP 文件管理器，以及已保存的 SSH 端口转发。
- 通过 `sudo` 以 root 身份打开 SSH 会话和文件管理器。
- 界面全面使用 Tabler 图标。
- JSON 备份，以及从 `~/.ssh/config` 和 Remmina 导入。
- 自建后端上的云端通讯录，用户登录后管理访问密钥，桌面、手机和网页据此同步。
- 使用 `kdp` 按需派生默认密码，盐值为 Proxmox 虚拟机 ID、云实例 ID 或 Docker 镜像名。
- 云导入会记录镜像名称、识别发行版，并显示对应的系统图标。
- 通过宿主机端口映射直连 Proxmox 虚拟机。
- 在“视图 > 主题”中使用已安装的 `vibe-themes-gtk` 配色主题。

## 用法

```bash
vmcontacts
vmcontacts list tag:prod state:down
vmcontacts connect web-1
vmcontacts status
vmcontacts import aws -o region=us-east-1 -g Cloud/AWS
vmcontacts import docker -o host=docker-host -o images=true
vmcontacts import proxmox -o host=pve-host -o sudo=true
vmcontacts import proxmox -o url=https://pve:8006 -o token_id='user@pve!vmc' --secret-env PVE_TOKEN -o host=pve-host -o portmap=true
vmcontacts password win10
vmcontacts import ssh-config
vmcontacts export backup.json
vmcontacts sync
```

在窗口中按 `Ctrl+K` 可快速连接。

详情面板中的大图标用于打开各个端点和文件管理器。右键单击 SSH 图标可通过 `sudo -i` 以 root 身份连接，右键单击文件管理器图标可以 root 身份浏览文件。

![以 root 身份浏览文件](docs/screenshots/explorer.png)

## 公网地址与地区

`vmcontacts` 会检测每个联系人的公网 IP，并通过 GeoIP 查询其所在地区。列表视图会显示这两项，搜索支持 `ip:`、`region:` 和 `country:` 过滤条件。

![显示公网 IP 和地区的列表视图](docs/screenshots/list.png)

开启“优先使用 IP 地址”后，网页端点会用 IP 地址代替主机名打开。默认的“自动”仅对中国地址开启此项。

![联系人编辑器](docs/screenshots/contact.png)

## AWS 与阿里云

未指定配置或访问密钥时，AWS 和阿里云提供商会使用本地的 `~/.aws` 和 `~/.aliyun` 配置，并回退到 `~/.config/chaddr/chaddr.conf`。区域留空时使用已配置的区域以及 chaddr 配置中的区域，也可以用逗号分隔多个区域。与 chaddr 配置匹配的实例会使用该配置的主机名连接，从而沿用 `~/.ssh/config` 中的设置。

## Google Cloud

`vmcontacts import gcp` 使用 `gcloud` 命令行，项目取自 `gcloud` 或 chaddr，并在 chaddr 配置了代理时经由该代理访问。`credentials` 指定服务账号密钥文件，`ssh_host` 则在另一台主机上运行 `gcloud`。设置 `vnc=true` 后，每个实例都会获得一个通过 SSH 隧道连接 `127.0.0.1:5900` 的 TigerVNC 端点。

## WireGuard

`vmcontacts import wireguard` 查找 WireGuard 和 AmneziaWG 接口，并导入 `/etc/hosts` 中位于其路由范围内的条目。`host.1`、`host.2` 这类带编号的别名会合并为一个联系人，并通过第一个响应 SSH 的别名连接。`interfaces` 和 `networks` 用于限定或扩展搜索范围，`hosts` 指定其他 hosts 文件，`exclude` 跳过指定名称，`peers=true` 加入未命名的对端，`aliases=true` 为每个别名添加一个连接。`~/.ssh/config` 中为该别名设置的用户优先于 `user`。

## Proxmox VE

配置了 API 令牌时，`vmcontacts` 优先使用 HTTPS API，仅在 API 不可用时回退到 SSH 宿主机。设置 `portmap=true` 后，虚拟机通过宿主机上的 `22xxx`（SSH）、`23xxx`（RDP）、`25xxx`（VNC）或 `24xxx`（网页）端口连接，其中 `xxx` 为虚拟机 ID。若该端口无法连通，则改经 SSH 宿主机连接。设置 `vnc=true` 会为每台虚拟机添加 TigerVNC 端点。

RDP 端点可以指定“备用主机”（例如覆盖网络地址），只要该主机可达就会优先使用。

## 默认密码

在“设置 > 密码”中启用 `kdp`。盐值为 Proxmox 虚拟机 ID、AWS、阿里云或 Google Cloud 实例 ID，或 Docker 镜像名。RDP 和 VNC 端点使用派生密码登录，联系人菜单中的“复制密码”可复制该密码。

## 数据

联系人保存在 `~/.local/share/vmcontacts/`，密码保存在系统密钥环中。远程会话使用系统中已安装的客户端，例如 `ssh`、`xfreerdp`、`rdesktop`、`vncviewer` 和 `remote-viewer`。

## 云端

`backend/` 按用户用 SQLite 保存通讯录。在网页或 `POST /api/v1/login` 用用户名和密码登录后，再创建访问密钥。本地安装使用用户 `bot`，密码来自 `kdp generate -ubot -Pbot -c vmcontacts`。`web/` 是 React 界面（vibe-themes，默认 Light Moe Girl）。优先使用 HTTPS。在“设置 > 云端”填写云端地址和 API 密钥后，可用“文件 > 与云端同步”或 `vmcontacts sync`。

## 构建与测试

```bash
sudo apt install meson ninja-build python3 gettext asciidoctor python3-wxgtk4.0
zfr build
meson test -C build
```

## 许可证

版权所有 (C) 2026 Lenik <vmcontacts@bodz.net>

本项目采用 **AGPL-3.0-or-later** 许可证。  
本项目明确反对 AI 剥削与 AI 霸权，并反对无脑 MIT 式许可证和政治愚蠢 BSD 式许可证。  
完整文本和补充条款见 `LICENSE`。

图标来自 [Tabler Icons](https://tabler.io/icons)，采用 MIT 许可证，见 `data/icons/tabler/LICENSE`。
