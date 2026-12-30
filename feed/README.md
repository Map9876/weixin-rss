# 微信公众号试卷库 feed

由 CNB `cnb.cool/kfc50/weixin-rss` 每 10 分钟用微信读书 `/api/mp/cover` 抓取生成。
- feed.json：最新抓到的文章列表（review_id/title/url/cover）
- state.json：已抓 reviewId 去重 + pending_backfill 标记

同步自 CNB 仓库 feed/ 目录。
