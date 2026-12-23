# 自定义校徽与赛事徽标配置说明

本目录用于为 **ICPC 风格滚榜工具 & 颁奖礼大屏 (`resolver/`)** 自动加载自定义校徽与赛事徽标，无需修改任何代码：

## 1. 赛事主办/联合徽标 (`logos/brand/`)
将 1~6 张透明背景 PNG（如校徽、学院徽标、协会/社团徽标）直接放入 `logos/brand/`，工具会按文件名顺序自动居中展示在滚榜封面与颁奖大屏底部，例如：
- `logos/brand/01_school.png`
- `logos/brand/02_college.png`
- `logos/brand/03_club.png`

可选背景装饰：放置 `logos/brand/wave_mask.png` 作为颁奖舞台半透明底纹。

## 2. 参赛学校校徽 (`logos/organizations/`)
按学校名称创建子目录并放入 `logo.png`（推荐正方形透明 PNG），滚榜时将自动按队伍所属学校匹配显示：
- `logos/organizations/星辰科技大学/logo.png`
- `logos/organizations/沧澜大学/logo.png`

> 注意：`.gitignore` 已自动忽略本目录下的图片文件，避免不小心将私有版权徽标提交到开源仓库。
