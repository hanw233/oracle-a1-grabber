# Oracle Always Free A1 抢机脚本

在自己的 Oracle Cloud 账号里，带安全守卫地重试创建 Always Free 的
`VM.Standard.A1.Flex` 实例。适用于主区域为日本大阪 `ap-osaka-1` 或
美国凤凰城 `us-phoenix-1` 的账号。

当前 Always Free A1 免费额度合计 **2 OCPU / 12 GB**（旧教程的 4 核 24 GB
已过时，不要照旧脚本开，会超额计费）。

> A guarded retry launcher for one Oracle Cloud Always Free Ampere A1
> instance in your own tenancy. Read-only by default; refuses to exceed the
> 2 OCPU / 12 GB free ceiling.

## 前置条件

1. 已注册 Oracle Cloud 账号，且主区域为大阪或凤凰城（免费实例只能建在主区域）。
2. 建议先设预算告警（Billing → Budgets，例如 1 美元）。告警只是通知、
   不会自动停机，配置仍要守住 2 OCPU / 12 GB、启动卷 50 GB
   （免费块存储总池 200 GB）。
3. 建好 VCN（Networking → Virtual Cloud Networks → Start VCN Wizard →
   “VCN with Internet Connectivity”）。脚本自动找其中的公网子网；
   没有子网时会停下来提示，不会乱建。
4. 生成 SSH 密钥：`ssh-keygen -t ed25519`。私钥只留在自己手里，
   脚本只需要 `.pub` 公钥文件。
5. 建 API 签名密钥：控制台头像 → My Profile → API Keys → Add API Key，
   按页面给的配置片段填 `~/.oci/config`（`region` 必须是主区域）。
   脚本只从 OCI 配置文件读凭据，无任何硬编码账号信息。

## 用法

```bash
pip install oci

# 只读检查（默认，不创建任何东西）：
python3 grab_a1.py --expect-region ap-osaka-1
# 凤凰城则换成：
python3 grab_a1.py --expect-region us-phoenix-1

# 确认无误后开抢（默认每 2 分钟轮一遍全部可用区，退避上限 15 分钟，
# 最长跑 4 小时；大阪 1 个可用区、凤凰城 3 个，脚本自动轮换）：
python3 grab_a1.py --expect-region ap-osaka-1 \
  --ssh-public-key-file ~/.ssh/id_ed25519.pub --launch
```

可选 `--allow-smaller`：2 核 12 GB 没容量时同轮再试 1 核 6 GB。
先拿到小规格不保证之后能扩到 2/12（扩容同样要容量），介意就别加。

## 安全边界

- 默认只读；没有 `--launch` 不会创建任何东西。
- 创建前和每轮重试前都查已有 A1 用量与同名实例，超过 2/12 或已存在就停，
  避免重复创建和超免费额度计费。
- 只对 “Out of host capacity / Out of capacity” 和 429 限流重试；
  权限、配额、镜像等其他错误直接停并报错，不无脑刷。
- 不指定 fault domain（Oracle 的容量排障建议之一）。
- 区域与 `--expect-region` 不一致直接拒绝。
- API 私钥、账号密码、卡号不要发给任何人，也不要提交进任何仓库。

## 合规说明

本脚本只用于在**自己的单个账号**内、免费额度内重试创建实例。
不要用它批量注册多账号、借卡或换身份绕过 Oracle 的风控——那违反
Oracle 条款，可能导致账号被封。注册被拒时走官方客服申诉，不要连环重试。

## 抢到之后别踩的坑

- **闲置回收**：Always Free 实例若 7 天内 CPU、网络（A1 还含内存）的
  95 分位利用率都低于 20%，Oracle 可能回收。机器要真正在用，
  重要数据另做备份，不要只放在这一台上。
- **试用期结束**：30 天试用结束时，超出 Always Free 的 A1 会被停用、
  30 天后删除（除非升级付费）。所以从一开始就守住 2/12。
- **升级 PAYG**：通常更容易开出容量、且免费额度内仍免费，但会带来
  预授权和超额计费风险；先别急着升级，抢不到再单独评估。
- 登录用户是 `ubuntu`；开好后先更新系统、确认 SSH 能连，再装自己的服务。

## License

MIT
