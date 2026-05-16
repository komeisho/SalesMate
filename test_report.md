# SalesMate 日历 & 提醒事项 诊断报告

## 测试环境
- macOS, Terminal (非 GUI 上下文)
- remindctl vlatest
- osascript (AppleScript)

## 测试用例与结果

| # | 测试项 | 结果 | 根因 |
|---|--------|------|------|
| 1 | remindctl status | ❌ Access Denied | macOS 权限：Terminal 进程未获 Reminders 授权 |
| 2 | osascript Calendar 直接查询 | ✅ 返回日历列表和大量事件 | — |
| 3 | remindctl authorize | ❌ 无法触发权限弹窗 | 非 GUI 进程无法触发系统弹窗 |
| 4 | osascript Reminders 直接查询 | ❌ 挂起(SIGTERM) | 同样权限问题，等待永不会出现的弹窗 |
| 5 | Server /api/calendar/today | ✅ 返回结构化状态 | 后端返回 `status/message/events`，前端可区分暂无日程和系统不可用 |
| 6 | Server /api/reminders | ⚠️ 优雅降级 | remindctl 无权限时返回 `permission_required`，前端继续展示 SalesMate 任务并提示授权 |
| 7 | 创建测试 Calendar 事件 | ✅ 成功创建 | — |
| 8 | Calendar 事件搜索 | ✅ 找到 "SalesMate 测试会议" | — |
| 9 | IMA 笔记创建/列表 | ✅ 正常 | — |

## 根因分析

### Issue 1 — Calendar 返回空
**根因**: 服务器 AppleScript 使用 `date "2026-05-10"` 做日期比较时，AppleScript 对该字面量的解析可能与 Python 生成的格式不完全兼容。直接用 `current date` 原生对象比较则正常工作。

**修复**: 通过 AppleScript 使用原生 `current date` 计算范围，并让接口返回 `status/message/events`。前端现在会显示暂无日程或权限/脚本错误，而不是一直加载。

### Issue 2 — Reminders 无权限
**根因**: WorkBuddy 的 Terminal 进程没有 macOS「提醒事项」的隐私授权。这是系统级安全限制，无法通过代码绕过。

**修复方案**: 
- 方案 A: 用户在「系统设置→隐私与安全性→提醒事项」中手动授权 Terminal
- 方案 B（已实现）: API 返回结构化降级状态，前端显示友好提示；SalesMate 自有任务不受影响

## 修复计划
1. [x] IMA 笔记 — 已修复
2. [x] Calendar — 改用原生 date 范围 + 前端状态提示
3. [x] Reminders — 添加无权限时的优雅降级
4. [x] 端到端验证核心页面：Dashboard、客户作战室、Pipeline、数据复盘
