# 诸天修仙 (AstrBot 移植版)

诸天修仙是一款基于 [AstrBot](https://github.com/Soulter/AstrBot) 的群聊文字修仙游戏。本项目基于 Python 重构，玩法参考[上游原作](https://gitee.com/mo-wuming/zhutianxiuxian1.0)，并在本地数值与逻辑上进行了大量优化与适配。

## 安装

要求 AstrBot `>=4.0,<5`。在插件管理中安装：

```text
https://github.com/wuhen007/astrbot_zhutianxiuxian
```

也可手动克隆到插件目录：

```bash
git clone https://github.com/wuhen007/astrbot_zhutianxiuxian.git \
  AstrBot/data/plugins/astrbot_zhutianxiuxian
```

安装后重启 AstrBot。插件支持 `aiocqhttp`、`qq_official` 和 `qq_official_webhook`；具体消息能力受平台接口限制。

## 加入公开机器人

欢迎大家来体验《诸天修仙》！这是作者提供的公开 QQ 机器人，使用 QQ 扫描下方二维码添加后，邀请机器人加入群聊即可开始游玩。游玩过程中如果遇到问题，或有玩法和体验上的建议，欢迎反馈；我们会根据实际情况排查、修复并持续优化。进群后发送 `#踏入仙途` 创建角色，再发送 `#修仙帮助` 查看玩法指引。

![诸天修仙公开 QQ 机器人二维码](./docs/qq-public-bot.png)

### 群主请开启完整体验设置

为了让机器人正常接收群内指令并发送修仙游戏通知，请群主点击机器人的头像进入设置：

1. 将“机器人可获取的群聊消息范围”设置为“获取群内全部消息”。
2. 开启“机器人主动在群聊内发言”。

设置位置如下图：

![群聊消息范围与主动发言设置步骤](./docs/qq-bot-group-permissions-steps.png)

![QQ 机器人群聊消息范围和主动发言设置示例](./docs/qq-bot-group-permissions-example.png)

## 开始游玩

在群聊发送 #踏入仙途 创建角色，再发送 #修仙状态 查看进度。

**新手起步福利**：
初入诸天，可使用以下兑换码获得物资助力（发送 #兑换码兑换 <完整码>）：
- 新手礼包（入门资源）
- 新年快乐（洗根/魔盒）
- 开工大吉（钓众生/定神丹）
- 无暇真我（群星秘钥）
- 一眼一纪，一梦星灭（纪元重礼，需秘境≥16或仙古≥14）

新手建议先按以下顺序起步：先 #修仙签到 和 #获取每日任务 领日常奖励，再 #闭关 120分钟 / #降妖 30分钟 攒修为和灵石；资源够后用 #突破、#破体 提升双轨境界，并尽早 #修仙帮助 浏览帮助目录。前三天以攒资源、做任务为主，境界推到第 2–3 境后再考虑秘境、职业和宗门。


## 玩法概览

- **修炼成长**：双轨修炼（练气/炼体）、命格定制、灵根洗炼、闭关与降妖挂机。
- **秘境探索**：普通秘境、仙古秘境（网格探索）、圣墟副本（呼吸法合成）。
- **战斗对抗**：天骄讨伐、圣地大战、PVP 比武与打劫。
- **长线经营**：药园种植、仙宠工坊、偷菜互动、纪元积累与大宇宙建设。
- **经济社交**：灵市炒股、拍卖行、宗门、师徒、道侣与道具防诈发放。

## 文档

- [新手攻略](./docs/新手攻略_诸天修仙_AstrBot移植版.md)：涵盖开局、修炼、职业、战斗、经营与师徒的详尽指南。
- [更新日志](./CHANGELOG.md)：版本演进与玩法调整。

## 配置与数据

- 数据库与面板文件位于 `data/plugin_data/astrbot_zhutianxiuxian`。
- 旧目录 `data/plugin_data/zhutian` 的数据会在首次启动时自动迁移，不会删除。
- 升级前建议备份插件数据目录。

## 开发验证

```bash
python -m unittest discover -s tests
python tests/selfcheck.py
python -m compileall -q main.py core infra
```

许可信息见 [LICENSE](LICENSE)。
