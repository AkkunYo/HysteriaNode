# HysteriaNode

[![GitHub Release](https://img.shields.io/github/v/release/AkkunYo/HysteriaNode?include_prereleases&label=release&color=blue&logo=github)](https://github.com/AkkunYo/HysteriaNode/releases/tag/prerelease)
[![Workflow Status](https://img.shields.io/github/actions/workflow/status/AkkunYo/HysteriaNode/main.yml?label=auto-update&logo=githubactions)](https://github.com/AkkunYo/HysteriaNode/actions)
[![License](https://img.shields.io/github/license/AkkunYo/HysteriaNode?color=green)](LICENSE)

自动化多协议代理节点聚合、双阶段测活与标准化订阅转换工具。

**订阅网站：** [HysteriaNode](https://hysterianode-site.blue-shadow-9cb5.workers.dev) — 支持 7 类订阅、复制链接、Clash 一键导入和文件状态查询。

网站源码位于 [`site/`](site/README.md)，与节点聚合脚本统一维护。Cloudflare Worker 读取本仓库的 Release 附件并缓存 5 分钟；节点更新后无需重新部署网站。

## 特性

- **多协议聚合**：支持 Hysteria2、VLESS、VMess、Trojan 等主流协议。
- **双阶段测活保障**：
  - **Stage A**：高并发异步探测，毫秒级剔除离线断连节点（针对 Hysteria2 等 UDP 协议智能放行，避免误杀）。
  - **Stage B**：Mihomo 分批检测导出的订阅链接和对应的 Clash 配置。连续两轮 HTTPS 请求均返回 204，且每轮耗时不超过 **2000 毫秒**，节点才会发布。VMess 只提供订阅链接，仅检测链接。
- **去重与精选**：忽略显示名称，合并连接参数相同的订阅链接。按最慢一次请求的耗时从低到高排序，精选列表每个目标地区最多保留两个不同的服务器与端口组合。
- **测量范围**：耗时包含连接和 TLS 握手，反映发布时 GitHub Actions 的网络状况。测活失败或没有合格节点时，保留上次成功发布的订阅。
- **标准化地区命名**：根据节点服务器地址或 DNS 解析结果查询 GeoIP，输出国旗、中文地区名称与协议类型（如 `🇯🇵 日本 01 [VLESS]`）。中转节点的实际出口可能位于其他地区。
- **定期自动更新**：GitHub Actions 每 6 小时自动聚合校验并发布至 Releases (Pre-release)，源码仓库保持干净零提交。

## 订阅链接一览

所有成品文件均自动发布在 [Releases (Pre-release)](https://github.com/AkkunYo/HysteriaNode/releases/tag/prerelease) 中，每次构建自动覆盖更新：

| 订阅类型 | 包含协议 / 说明 | 官方源地址 (GitHub Direct) | 镜像加速地址 (推荐) |
|---|---|---|---|
| **全类型聚合（推荐）** | 所有通过测活的有效节点集合 | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/subscribe.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/subscribe.txt) |
| **特选指定国家** | 西/墨/巴/英/菲/印/日/新/法/加/澳/意/葡/泰/印尼/荷 (每国至多2个) | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/selected.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/selected.txt) |
| **仅 Hysteria2** | 仅 Hysteria2 高速节点 | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/hysteriaNode.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/hysteriaNode.txt) |
| **Clash 配置文件** | 包含自动分流、地区策略组与规则集的完整 YAML | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/clash.yaml) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/clash.yaml) |
| **VLESS 独立** | 仅 VLESS 协议 | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/vless.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/vless.txt) |
| **VMess 独立** | 仅 VMess 协议 | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/vmess.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/vmess.txt) |
| **Trojan 独立** | 仅 Trojan 协议 | [下载 / 导入](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/trojan.txt) | [点击复制 / 导入](https://hk.gh-proxy.org/https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/trojan.txt) |

### ISP 优选订阅

订阅地址为 [isp.txt](https://github.com/AkkunYo/HysteriaNode/releases/download/prerelease/isp.txt)，可用 `-ISP$` 匹配全部入选节点。

GitHub Actions 在生成全量订阅后运行 `python3 isp.py`。只有筛选到合格节点时，才会在 Release 中更新 `isp.txt`。首次筛选没有结果时不会创建附件。后续空结果、超时或筛选失败时保留旧版，请查看附件的更新时间。网站上的七类订阅保持独立。

1. Mihomo 通过各节点访问 ipify 和 IPQuery，要求两个 HTTPS 服务返回相同的公网出口。相同出口只保留原测活排序中最靠前的节点。出口查询的单次连接超时为 5 秒，全量订阅仍使用双轮 2000 毫秒的标准。
2. 排除机房、移动网络、已识别的云厂商、VPN 和 Tor 出口。单独的代理标记不会触发淘汰。配置 GitHub Actions Secret `IPAPI_IS_KEY` 后，使用 [ipapi.is](https://ipapi.is/docs.html) 完整接口。未配置时使用 IPLocate。查询仅向分类服务提供出口 IP，不发送订阅内容。
3. [ProxyCheck](https://proxycheck.io/api/) 明确标记为住宅网络，且 ASN 和运营主体均属于 ISP 时，标为 `[家宽]-ISP`。这是数据库判断，无法验证实际装机地址。明确标为托管或无线网络的出口不收录。
4. 收录所有符合条件的家宽节点。少于 10 条时优先补充 `[疑似家宽]-ISP`，包括住宅类型明确但 ASN 属于企业的 ISP，以及分配类型为空但 ASN 和运营主体均属于 ISP 的出口。仍不足 10 条时，按测活排序补充 ASN 和运营主体均为 ISP 的企业网络，单独标为 `[企业]-ISP`。分类请求失败时跳过对应节点。匿名 ProxyCheck 每轮最多查询 25 个候选，遇到限流停止查询。

## 客户端支持与使用说明

1. **兼容客户端推荐**：
   - **Windows / macOS / Linux**：[Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)、[Mihomo Party](https://github.com/mihomo-party-org/mihomo-party)、[NekoRay](https://github.com/MatsuriDayo/nekoray)、[v2rayN](https://github.com/2dust/v2rayN)
   - **Android**：[NekoBox for Android](https://github.com/MatsuriDayo/NekoBoxForAndroid)、[Clash Meta for Android](https://github.com/MetaCubeX/ClashMetaForAndroid)、[v2rayNG](https://github.com/2dust/v2rayNG)
   - **iOS**：Shadowrocket、Loon、Stash、Sing-box
2. **导入步骤**：
   - 复制上方所需格式的订阅链接（网络受限环境建议使用加速地址）。
   - 在客户端中新建订阅并更新节点。
   - 建议将客户端的**定时自动更新**间隔设置为 6 小时或 12 小时，以同步最新的测活可用节点。

## 免责声明与风险提示 (Disclaimer & Security Warning)

### 1. 节点安全性与隐私风险
本项目自动收集、探测与整理的所有节点数据均抓取自互联网公开渠道。
- **严禁传输敏感隐私数据**：公开节点的出入口流量存在被第三方镜像、监听、记录日志或中间人劫持的潜在风险。切勿通过公共免费节点登录网上银行、个人邮箱、输入账号密码等进行任何高敏操作。
- **不保证连通稳定性与可用性**：本项目不对节点的网络延迟、传输速率、长效可用性作任何明示或暗示的保证。

### 2. 合规使用与法律界限
- 本项目开源代码仅供计算机网络协议研究、网络编程实践及自动化运维技术交流学习使用。
- 任何个人或组织在使用本项目提供的代码或节点数据时，必须严格遵守所在国家与地区的法律法规。
- 严禁将本项目用于任何违法犯罪、商业倒卖、未授权渗透攻击或违反网络安全规定的行为。因使用或滥用本项目产生的任何直接或间接法律责任、行政处罚或财产损失，均由使用者自行承担，与本项目开发者及贡献者无关。

## 开源协议

本项目采用 [MIT License](LICENSE) 授权。
