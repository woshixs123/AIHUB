# AIHUB 中英文 i18n 引入方案

> 状态：**P0–P7 全部完成（2026-12-09）** · 已实施并通过验收（见 §7 P7 验收结果）
> 参照：`cvat-src`（CVAT 2.84.1-alpha，HEAD `e13066f`）+ 本项目当前源码
> 结论先行：**上游没有可移植的 i18n 实现**，本项目需要"自建基础设施 + 复用上游英文原文作 key"。

---

## 0. 摘要

| 项 | 结论 |
|---|---|
| 上游可移植性 | **零**。CVAT 前端无 i18next / react-intl / messages 常量；后端 `USE_I18N=True` 但仅 4 处 gettext、无 `locale/` 目录，实际等价单语英文 |
| 本项目规模 | 前端 530 个 ts/tsx 中 **245 个含中文、约 2167 条**；后端 68 个 py 中 **55 个、约 617 条** |
| 关键结构特征 | 中文**多数不在 tsx**：JSX 文本仅 366 处，字符串字面量 1801 处（reducer / action / config / option 表） |
| 建议选型 | `i18next` + `react-i18next`，key 直接使用**英文原文** |
| 覆盖范围 | 主站 UI、管理后台（独立入口）、后端 API 消息、邮件模板、dayjs/antd locale |
| 预估工作量 | 约 **12–14 人日**（基础设施 2 天 + 迁移 8–10 天 + 验收 2 天）；若启用"上游英文回填"可省 30–40% |

---

## 1. 现状盘点

### 1.1 CVAT 上游：确实没有 i18n

| 检查项 | 命令/位置 | 结果 |
|---|---|---|
| 前端依赖 | `cvat-ui/package.json` | 无 `i18next` / `react-i18next` / `react-intl` / `formatjs` |
| 前端目录 | `find cvat-ui/src -iname "*i18n*" -o -iname "*locale*" -o -iname "*translat*"` | 空 |
| 前端文案常量 | `find cvat-ui/src -iname "*messages*" -o -iname "*strings*"` | 空 |
| 代码用法 | `grep -rn "i18next\|react-intl\|formatMessage\|FormattedMessage"` | 空 |
| 后端设置 | `cvat/settings/base.py:495,499` | `LANGUAGE_CODE="en-us"`, `USE_I18N=True` |
| 后端 gettext | `grep -rn gettext cvat/apps --include=*.py` | 仅 4 文件、无 `locale/` 目录、无 `.po/.mo` |

结论：**CVAT 的 UI 文案是英文硬编码在 JSX 里的**。这对我们是好事——它构成了一份高质量的"英文原文语料库"，可以在迁移时反查回填（见 §6.4），但**架构必须自建**。

### 1.2 本项目：三个运行时，2167 + 617 条

统计口径见 `.workbuddy/tmp/i18n_scan.py`（排除注释/docstring，只计 `>文本<` 与含中文的字符串字面量）。

**前端按目录（Top 20）**

| 区域 | 文件 | JSX 文本 | 字符串 | 小计 |
|---|---:|---:|---:|---:|
| `components/annotation-page`（含 containers 42） | 77 | 101 | 489 | **590** |
| `admin/pages` | 5 | 75 | 95 | **170** |
| `reducers` | 3 | 0 | 159 | **159** |
| `components/labels-editor` | 8 | 8 | 99 | **107** |
| `components/jobs-page` | 7 | 6 | 87 | 93 |
| `components/tasks-page` | 8 | 10 | 79 | 89 |
| `components/create-task-page` | 8 | 19 | 70 | 89 |
| `components/projects-page` + `project-page` | 11 | 7 | 76 | 83 |
| `ui/packages/*`（16 文件） | 16 | 0 | 74 | **74** |
| `components/header` | 6 | 31 | 35 | 66 |
| `components/trainings-page` | 1 | 13 | 51 | 64 |
| `components/profile-page` | 7 | 5 | 46 | 51 |
| `components/requests-page` | 4 | 3 | 35 | 38 |
| `utils`（含 opencv-wrapper） | 9 | 0 | 49 | 49 |
| 其余（导入导出/模型/存储/登录等） | ~70 | ~50 | ~330 | ~380 |
| **合计** | **245** | **366** | **1801** | **2167** |

**单文件 Top 8**

| 条数 | 文件 | 性质 |
|---:|---|---|
| 143 | `reducers/notifications-reducer.ts` | 全部是通知文案（reducer 里拼字符串） |
| 64 | `components/trainings-page/trainings-page.tsx` | 本项目新增功能，上游无对应 |
| 61 | `admin/pages/account.tsx` | 独立入口 |
| 48 | `admin/pages/mail.tsx` | 独立入口 |
| 44 | `components/labels-editor/label-form.tsx` | 上游有同名文件 |
| 43 | `components/import-dataset/import-dataset-modal.tsx` | 上游有同名文件 |
| 40 | `containers/.../objects-list.tsx` | 上游有同名文件 |
| 37 | `components/annotation-page/top-bar/left-group.tsx` | 上游有同名文件 |

**后端按目录**

| 目录 | 文件 | 条数 |
|---|---:|---:|
| `app/services`（backup/mailer/training/sam…） | 17 | 256 |
| `app/api/v1`（HTTPException detail） | 18 | 214 |
| `app`（main/config 等） | 2 | 101 |
| `app/models`（枚举注释/校验消息） | 9 | 18 |
| `app/schemas` | 5 | 12 |
| 其余 | 4 | 16 |
| **合计** | **55** | **617** |

### 1.3 现有基础设施

| 项 | 现状 | 影响 |
|---|---|---|
| antd 组件文案 | `ui/src/index.tsx:157` `<ConfigProvider locale={zhCN}>` | 需改为随语言切换 |
| dayjs | `ui/src/utils/dayjs-wrapper.ts:18` 硬编码 `dayjs.locale('zh-cn')` | 需改为随语言切换 |
| 通知状态 | `NotificationState.message: string`（成品字符串） | reducer 里翻译，切换语言后旧通知不重译（可接受） |
| 错误展示 | `ErrorState.message: string` + `reason: Error` | 同上 |
| 管理后台 | `ui/admin.html` + `src/admin/main.tsx`，**Tailwind + shadcn，无 antd** | 需独立接入，但比主站简单（无 antd locale） |
| 后端错误 | `HTTPException(404, "项目不存在")` 硬编码 | 需集中化，见 §4.8 |
| 站点名称/描述 | `system_settings` 已配置化（`site_name` 等） | 品牌名不翻译，保持配置驱动 |
| 邮件 | `services/mail_template.py` + DB `mail_tpl_<name>_subject/_body` | 需支持双语模板 |

### 1.4 可移植 vs 必须自建

- **可复用**：CVAT 的英文原文（迁移时作为 en 译文来源）、汉化时已建立的"中文 ↔ 上游文件"映射关系。
- **必须自建**：i18n 运行时、locale 文件、key 规范、语言切换、后端消息字典、校验工具链。

---

## 2. 目标与范围

**做**
1. 主站 UI 全量文案中英双语，可在界面内切换并持久化。
2. 管理后台（`/admin`）同样支持中英双语。
3. 后端面向用户的文案（API 错误、备份/训练失败原因、邮件正文）按请求语言返回。
4. antd / dayjs / `<html lang>` 随语言联动。
5. 防回流门禁：新增代码不得直接写中文文案。

**不做（本期）**
- 第三种语言（结构预留，不实现）。
- 数据库里**用户录入的内容**（任务名、标签名、项目描述、标注结果）不翻译。
- API 枚举值本身（`annotation`/`validation`/`completed`）不翻译，只翻译其显示名。
- 日志、docstring、开发期断言（`checkObjectType` / `ArgumentError`）不翻译。
- OpenAPI 文档、审计日志、`audit_logs` 内容不翻译。

---

## 3. 技术选型

### 3.1 框架对比

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| **i18next + react-i18next** | 生态最成熟；`t()` 可在组件外调用（reducer/action 必需）；插值/复数/命名空间/懒加载齐备；TS 类型可推导 | 需约定 `keySeparator: false` | **采用** |
| react-intl (FormatJS) | ICU 语法强 | 需要 Provider + hooks，**reducer 里无法直接调用**；改造成本高 | 否 |
| Lingui | 编译期提取 | 需要 Babel 插件改构建链，与现有 Vite 配置耦合 | 否 |
| 自研字典 | 零依赖、可控 | 复数/插值/懒加载全要自己写；维护成本长期更高 | 否 |

本项目 `NotificationState.message` 是字符串、且在 **reducer / action（非组件）** 里生成 181 条文案，这一条就足以排除 react-intl。i18next 的 `i18n.t()` 单例可在任意模块调用，是决定性理由。

### 3.2 key 形态：用英文原文（关键决策）

| 维度 | A. 英文原文 key `t('Delete the task?')` | B. 语义 key `t('tasks.actions.delete')` |
|---|---|---|
| 与 CVAT 同步的 diff 成本 | **极低**：上游 `Delete the task?` → 我们的 `t('Delete the task?')`，diff 只有一层包裹 | 高：需额外维护"英文 ↔ 语义 key"映射表 |
| 迁移成本 | **低**：现有中文译文直接进 `zh.json` 的 value，key 从上游文件找回 | 高：2167 条都要先起名 |
| 可读性/可搜索 | 代码里直接看到文案，grep 英文即可定位 | 需跳转 locale 文件 |
| 句子改动敏感性 | 改一个字就换 key（用"旧 key 兼容期"缓解） | 稳定 |
| 翻译平台友好度 | 一般（长 key） | 好 |

**选择 A**，理由是：本项目最高原则是"与 CVAT 逐行对齐、便于逐个文件 diff 同步"，B 方案引入的额外映射表会成为长期负担；且 2167 条文案里很大比例是**短句/短语**（按钮、列名、提示），原文 key 完全可读。

配套约定（必须写进 README，防止误用）：
```ts
i18n.init({
  keySeparator: false,        // 英文原文含 "." 太常见（句末），绝不能被当作层级
  nsSeparator: false,         // 原文里 ":" 也很常见；将来拆 ns 用 t(key, { ns })
  interpolation: { escapeValue: false },
  returnEmptyString: false,
  // 必须是 'en'，绝不能是 'zh' —— 见下方「P0 实施记录」第 1 条
  fallbackLng: 'en',
});
```

> **P0 实施记录（2026-12-09）** —— 三个实测踩到的坑，后续批次不得回退：
>
> 1. **`fallbackLng` 必须是 `'en'`**。key 就是英文原文、`en.json` 基本为空，若 fallback 指向 `zh`，
>    英文界面下 `t('Projects')` 会回落到中文「项目」，整个英文界面变回中文（实测已复现）。
>    指向 `en` 时，en 查不到就返回 key 本身，正是想要的英文原文。
> 2. **`ConfigProvider` 必须从 `antd/lib/config-provider` 导入**，不能用 `import { ConfigProvider } from 'antd'`。
>    本项目其它 antd 组件都是 `antd/lib/*`（CJS 入口），ESM 入口是**另一份 React context 实例**，
>    locale 传不进去。这个 bug 改造前就存在（中文界面下分页一直是 `Previous Page` / `12 / page`），
>    P0 顺手修掉了。同理 locale 用 `antd/lib/locale/zh_CN`（`antd/locale/zh_CN` 是 CJS 转发，
>    导出形如 `{ default: … }` 且无 `__esModule`，interop 后会交给 antd 一个包装对象）。
> 3. **`antd` 的中文文案与 dayjs 是两套独立开关**：antd 靠 `ConfigProvider.locale`，
>    dayjs 靠全局 `dayjs.locale()`（在 `i18n.on('languageChanged')` 里切）。
>    实测中文 `12 条/页` + `5 分钟前`，英文 `12 / page` + `5 minutes ago`，两者都随 `<html lang>` 同步。

> **P1 实施记录（2026-12-09）** —— 新增踩坑，后续批次沿用：
>
> 1. **`<Trans>` 必须用 `components={[...]}` 传占位节点**。写 `<Trans i18nKey='a <0></0> b'><Icon /></Trans>`
>    时自闭合子元素不会被当成 `<0>` 的内容，图标会消失、英文还会整句不渲染。
>    正确写法：`<Trans i18nKey='... <0></0> ...' components={[<Icon key='x' .../>]} />`。
> 2. **中英文语序不同的句子只能用 `<Trans>`**，例如播放器步长那句
>    （中：选择 ⟨⟩ 或 ⟨⟩ *时跳过的帧数*；英：*Number of frames skipped when selecting* ⟨⟩ or ⟨⟩）。
>    按片段拆 `t()` 会把语序钉死，某种语言必然别拗。
> 3. **显示名与 URL 必须拆成两个变量**。`[{{type}} {{id}}](/{{type}}s/{{id}})` 里如果 `{{type}}`
>    是翻译后的「项目」，中文界面会拼出 `/项目s/5` 而 404。改为 `{{type}}`（显示名）+ `{{typePath}}`（英文原值）。
>    与上游一致：英文取值 `project/task/job` 不变，只翻显示名。
> 4. **门禁脚本三处必修**（P1 全部踩过）：跨行 `t(\n 'key'` 要整文件去注释后再扫（逐行会漏）、
>    `t('a ' + 'b')` 相邻拼接要合并、`'\n'`/`\'` 等转义要还原成运行时值再与 zh.json 比对；
>    另外 `<Trans i18nKey>` 也是 key 来源，不采集会让这些 key 悄悄腐烂。

---

## 4. 架构设计

### 4.1 目录结构

```
ui/src/i18n/
  index.ts                  # init、语言检测、setLanguage、导出 t
  resources.ts              # 静态导入 en/zh（首屏必需，约 40KB gzip）
  locales/
    en.json                 # { "Delete the task?": "Delete the task?" }
    zh.json                 # { "Delete the task?": "删除任务？" }
  namespaces/               # 可选：annotation.json / admin.json（懒加载）
  types.d.ts                # 由脚本生成的 key 联合类型（可选）

ui/packages/aihub-core/src/i18n/
  keys.ts                   # 库内只导出 message key 常量，不 init i18next
  errors.ts                 # ServerError 等：携带 key + params，不携带成品文案
```

**为什么库内不 init**：`aihub-core` 被主站与（未来）其他宿主共用，不应绑定一个全局语言状态。库只负责"抛出可翻译的 key + 参数"，翻译由宿主完成。这也与上游 `cvat-core` 只抛英文 message 的边界一致。

### 4.2 初始化与语言检测

```ts
// 优先级：用户显式选择(DB) → localStorage → navigator.languages → 'zh'
export const LANGUAGE_STORAGE_KEY = 'aihub-language';
```

- 首屏同步 `i18n.init`（语言资源静态导入），避免"先英文后中文"的闪烁。
- `setLanguage(lng)`：写 localStorage → `i18n.changeLanguage` → 同步 antd `ConfigProvider locale`（`zhCN`/`enUS`）→ `dayjs.locale('zh-cn'/'en')` → `document.documentElement.lang` → 若已登录，异步 `PATCH /api/users/{id}` 写偏好。
- `index.html` 的 `<title>` 与 `admin.html` 的标题也需按语言设置（在入口 JS 里赋 `document.title`）。

### 4.3 命名空间划分

| 命名空间 | 覆盖 | 说明 |
|---|---|---|
| `common` | 按钮、确认、分页、通用提示 | 复用率最高 |
| `auth` | 登录/注册/改密/邮箱验证 | 含登录页语言切换（未登录也可切） |
| `resources` | 项目/任务/作业列表与详情 | CVAT 资源域 |
| `annotation` | 标注页（590 条，最大） | 可懒加载，标注页首屏体积敏感 |
| `training` | 训练/模型（本项目新增） | 上游无对应，全新建 |
| `admin` | 管理后台 | 独立入口，独立 ns |
| `errors` | 前端自造错误 + 后端错误码 | 见 §4.8 |

初期为降低复杂度，可**只用两个文件**（`en.json` / `zh.json`），用 `::` 前缀模拟 ns；等 annotation 体量压迫首屏时再拆（拆分包已预留）。

### 4.4 三种调用场景

```tsx
// ① 组件内
const { t } = useTranslation();
<Button>{t('Open')}</Button>

// ② reducer / action / 工具函数（非组件）
import i18n from 'i18n';
message: i18n.t('The project has been restored successfully. Click here to open')

// ③ 句子中间夹组件（上游大量存在）
<Trans i18nKey="Press <0>here</0> to open the project">{{}}</Trans>
```

**关于 ② 的取舍**：`NotificationState.message` / `ErrorState.message` 都是 `string`。若改成"存 key+params、渲染时翻译"，需要改动 reducer 的公共类型，影响 25+ 个 reducer 文件和 `cvat-app.tsx` 的展示逻辑。**建议先用 `i18n.t()` 在生成处翻译**（历史通知不随语言切换重译，可接受），把"存 key"留作二期优化。

**插值与复数**：所有 `\`${n} 个对象\`` 一律改 `t('{{count}} objects', { count: n })`；英文复数用 `_one` / `_other` 后缀（`"{{count}} objects_one"` / `"_other"`），中文两者给同一译文。

### 4.5 antd / dayjs / html lang 联动

| 目标 | 现状 | 改法 |
|---|---|---|
| antd | `index.tsx` 固定 `zhCN` | ✅ P0 已完成：`I18nProvider` 用 `useTranslation` 订阅语言，`ConfigProvider` 跟随。**导入路径必须是 `antd/lib/config-provider`**（详见 §3.2 下的 P0 记录第 2 条） |
| dayjs | `dayjs-wrapper.ts` 固定 `zh-cn` | 改为 `dayjs.locale(getLanguage())`，并 import `dayjs/locale/en` |
| 日期格式 | 多处 `format('YYYY年MM月DD日')` | 改为 `t`/`localeData` 驱动，或统一 `utils/format-date.ts`（zh: `YYYY年M月D日`，en: `MMM D, YYYY`） |
| `<html lang>` | 未设置 | `setLanguage` 时同步，影响浏览器翻译/字体回退 |
| 相对时间 | `relativeTime` 插件已启用 | dayjs locale 切换后自动正确 |

### 4.6 库层（`ui/packages/*`）边界

现状：`aihub-core` / `aihub-canvas` / `aihub-data` 共 16 文件 74 条（集中在 `server-proxy.ts` 的进度文案与 `canvasView.ts` 的 `图像已删除`）。

方案：
- `aihub-core`：错误对象改为携带 `messageKey` + `params`（`ServerError` 增加 `key` 字段），`server-proxy` 的进度文案改为回调/事件携带 key。
- `aihub-canvas`：画布内文本（如"图像已删除"）由宿主传入 `getText(key)`，不直接 import i18n。
- `aihub-data`：74 条里若有纯数据层错误，同样 key 化。

工作量小（74 条），但**必须在 P1 前定好接口**，否则后期返工。

### 4.7 管理后台（独立入口）

- `admin.html` 独立打包、无 antd。引入同一份 i18n 实例（复用 `ui/src/i18n`，通过 `@admin/*` 别名引用）。
- 语言来源：与主站共用 `localStorage` 键，切换后互相生效。
- `src/admin/main.tsx` 增加 `<I18nextProvider>`（或直接用同步的 `i18n.t`，admin 页面全为函数组件，hook 可用）。
- 170 条按 5 个页签分：overview / account / mail / settings / login。

### 4.8 后端 API 消息

**契约不变**：仍返回 `{"detail": "..."}`，前端只展示字符串。因此后端只需"按请求语言选一份译文"。

```python
# server/app/core/i18n.py（新增）
SUPPORTED = ("zh", "en")
def resolve_locale(request: Request) -> str:   # Accept-Language → zh|en，默认 zh
    ...

# server/app/locales/messages.py（新增，dict 结构，无需 gettext/Babel）
MESSAGES = {
    "task.not_found": {"zh": "任务不存在", "en": "Task not found"},
    "project.not_found": {"zh": "项目不存在", "en": "Project not found"},
    ...
}

def api_error(status_code: int, key: str, **params) -> HTTPException:
    ...
```

改造点：`app/api/v1/*.py` 的 214 条 `HTTPException(...)` 全部换成 `api_error(404, "task.not_found")`。`services/*.py` 的 256 条（备份拒收原因、训练失败、邮件错误）改为抛"key + 参数"，由 API 层统一翻译。

**为什么不引 Flask-Babel/gettext**：只有 617 条、两种语言、无 `.po` 工作流需求；一个 dict + 一个 `api_error()` 足够，也避免与上游 Django 的 i18n 机制产生"看起来一样其实不通用"的误解。

**枚举值**：`status` 等保持英文入库/出参，前端映射：
```ts
const STATUS_LABEL: Record<string, string> = { annotation: t('Annotation'), ... };
```
（现已存在类似映射函数，只需把中文换成 t。）

### 4.9 邮件模板

- 现状：`mail_tpl_<name>_subject|_body` 存 `system_settings`，单份中文。
- 方案：键名扩展为 `mail_tpl_<name>_<locale>_subject|_body`，`<locale> ∈ {zh, en}`；发送时按"收件人偏好 → 请求语言 → zh"选择，缺英文时回落中文并在日志 warn。
- 后台 `admin/pages/mail.tsx` 增加语言 tab 编辑。
- 工作量约 0.5 天（模板正文本身需人工英译，`mail_template.py` 53 条）。

**P5 落地情况（2026-12-09）**：

- `mail_template.TEMPLATES` 改成按语言档分档：`label` / `description` / `subject` / `body` 都是 `{zh, en}`；
  新增 `default(name, field, locale)` 与 `resolve(cfg, name, locale)`，取值优先级
  **该语言档入库值 → 旧键（仅中文档）→ 该语言档出厂值 → 中文出厂值**。
- 旧键兼容：`system_settings.SCHEMA` 仍保留 `mail_tpl_<name>_subject|_body`（默认空串、`hidden`），
  只读；老站点上改过的中文模板升级后照旧生效，无需迁移脚本。
- `mailer.render_mail(cfg, name, variables, locale="zh")`，`send_*` 全部加 `locale` 形参（默认 zh）。
  **调用点暂不传 locale**：按 §4.10 一期只有 localStorage 偏好，没有服务端口径；
  P6 做后端消息本地化时再把请求语言接进来。
- 后台接口按语言档读写：`GET /api/admin/mail-templates` 每个模板返回 `locales: {zh, en}`；
  `PUT` 带 `locale`；`DELETE ...?locale=en` 只重置该档（不带则两档都重置）；`POST .../preview` 带 `locale`；
  `POST /settings/test-mail` 也支持 `locale`。
- 英文出厂文案的出处（AGENTS.md 规则）：验证邮件主题 `Confirm your email address`、
  正文小标题 `Confirm Your Email Address` / `Thank you for signing up for …` / `Confirm` /
  `If you didn't request this, please ignore this email.` 取自
  `cvat/apps/iam/templates/account/email/email_confirmation_{subject.txt,message.html}`；
  密码重置主题 `Password Reset E-mail` 与正文 `You're receiving this email because you requested a password reset …`
  取自 `cvat/apps/iam/templates/authentication/password_reset_key_{subject.txt,message.html}`；
  上游没有的（账号创建通知、测试邮件、按钮文案）自撰并在代码注释里标注。

**P6 落地情况（2026-12-09）**：

- 新增 `app/locales/messages.py`（`MESSAGES: {key: {zh, en}}`，约 200 条）与
  `app/core/i18n.py`（`translate()` / `api_error()` / `api_error_from()` / `LocalizedError` /
  `LocaleMiddleware`）。**契约不变**，仍是 `{"detail": "..."}`，只是按请求语言选一份译文。
- 语言来源：`X-Locale` → `Accept-Language` → `zh`。优先 `X-Locale` 是因为浏览器会自动给
  `Accept-Language` 填系统语言，会把站内偏好覆盖掉；主站 `aihub-core/src/axios-config.ts` 的
  请求拦截器与后台 `admin/api.ts` 都注入这个头（库层直接读 `localStorage['aihub-language']`，
  不反向依赖 `ui/src/i18n`）。
- `LocaleMiddleware` 是**纯 ASGI 中间件**（不是 `BaseHTTPMiddleware`），用 `ContextVar` 传语言，
  不额外拷贝上下文。
- API 层：123 处 `HTTPException(中文)` 全部改为 `api_error(status, "key", **params)`；
  服务层异常的 `str(exc)` 改用 `api_error_from()`，自动识别 `LocalizedError` 并重取译文。
- 服务层：`BackupError` / `DatasetError` / `TrainingError` / `SamError` / `InferenceError` /
  `ShareError` / `GpuUnavailable` / `MailSendError` / `MailNotConfigured` 统一继承
  `LocalizedError`，构造改为 `(key, **params)`；`str(exc)` 仍返回当前语言译文，日志观感不变。
- 顺带本地化的"非错误"文案：`Request.message`（导出/导入/自动标注进度与结果）、训练
  `state.json` 的 message、`audit_logs.summary`（**按写入时的语言落库**，历史记录不随界面
  语言重写）、操作回执（`{"detail": "已保存"}` 等）、重置密码链接提示、配置项校验消息。
- 配置项：`system_settings.SCHEMA` 的 `label` 改成 `{zh, en}`，新增 `label_of()`；
  `public_schema()` 按当前语言出 label；`_coerce()` 改抛 `LocalizedError`（原 `ValueError`），
  捕获点改为 `except (ValueError, LocalizedError)`。`core/password.py` 同改。
- 邮件：`render_mail` / `send_*` 的 `locale` 默认改为 `None`（= 取当前请求语言），
  P5 留的"调用点暂不传"已接上；训练子进程通过 `config["locale"]` 拿到父进程语言
  （子进程没有请求上下文）。
- 占位符命名约束：`translate(key, locale=..., **params)` 的 `locale` / `key` 是形参名，
  **消息里不能出现 `{locale}` / `{key}`**，用 `{lang}` / `{name}` 代替（已踩过一次）。

**已知边界（P6 未覆盖，P7 视需要补）**：

- `cli.py`（约 100 条）：`aihub init/run/doctor` 的终端输出，面向运维，保持中文。
- `services/backup.py`（约 28 条）：导入时 `ignored` 清单的原因说明（"标签「X」本系统不支持"
  之类），随导出产物落在 zip 里，属一次性文档。
- `services/trainer_worker.py` 的逐轮日志与 `print`（`[aihub] ... 开始训练`）：训练日志流，
  与 ultralytics 自己的英文输出混排。
- 所有 `logger.*` 的运维日志保持中文（不面向终端用户）。

**P7 落地情况（2026-12-09，收尾）**：

- **前端中文残留清零**：`node scripts/i18n-check.mjs` 的 `cjk` 检查从"只查迁移清单"
  改为**全站 535 个 ts/tsx 全量扫描**，扫出的 88 处残留全部迁移完毕（34 个文件）。
  `ui/src/i18n/migrated-files.json` 已删除，脚本不再读它。
- **`i18n-ignore` 豁免机制**：`DEFAULT_PROJECT_SUBSETS = ['训练','测试','验证']` 这类
  "数据而非文案"的常量（写进 DB、按字符串比较）在目标行或上一行写 `i18n-ignore` 标注豁免。
  **踩坑**：脚本是"先去注释再扫 CJK"，标记写在注释里会被一起抹掉 —— 必须回**原始文本**
  匹配标记（现在同时保留 `stripped` 与 `rawText` 两份内容）。
- **动态 key 的判定**：`t(StatesOrdering.ID_ASCENT)` / `i18n.t(shapeType.toUpperCase())` /
  `i18n.t(featureDescription)` 这类把枚举值、常量当 key 传的写法，静态扫描看不到调用点，
  原先会报一堆"未被使用"。现在两道措施：
  1. 收集源码里**所有字符串字面量**（含 `'a' + 'b'` 相邻拼接合并），词表 key 命中字面量
     即视为"字面量 + 动态 t()"使用，不报死词条（当前 15 条）；
  2. 拼出来的 key（如 `shapeType.toUpperCase()` → `RECTANGLE`）登记在 `DYNAMIC_KEYS`。
- **文案即逻辑的收尾**：`reducers/index.ts` 的 `StatesOrdering` / `Workspace` /
  `ColorBy` / `NavigationType` 等枚举**值**一律改回上游英文（`'ID - ascent'`、`'Layer'`、
  `'Standard 3D'`、`'filtered'`），显示处才 `t(值)`；这样中英文切换不会污染比较与持久化。
- **本轮迁移的残留分布**（供回溯）：`actions/*`（annotation/tasks/csv-export/invitations/
  organization）、`reducers/import-reducer`、`components/{bulk-progress,bulk-wrapper,
  email-confirmation-pages×3,export-csv-button-hoc,layout-grid,md-guide×2,profile-page×5,
  reset-password-confirm-page×2,selectors/organization-selector}`、`utils/{fetch,quality,
  to-clipboard,opencv-wrapper×2}`、`aihub-core/annotations-actions/actions-worker`、
  `admin/components/ui/{pagination,password-input,sidebar}`、`utils/modals.ts`。
  英文原文全部照 `cvat-src` 同名文件；上游没有的（OpenCV 静态资源自检、admin 的 shadcn
  组件 aria 文案）自撰并在代码里标 `i18n: 上游无对应（本项目新增）`。
- **worker 里的文案**：`actions-worker.ts` 是 Web Worker，宿主的翻译函数注入不到里面，
  与上游一致直接用英文（`Unknown error`），不参与双语。
- **已知遗留（P7 明确不做）**：见上方"已知边界"四条（cli / backup ignored / 训练日志 /
  logger），以及**已经落库的历史文案**——请求卡片 `Request.message`、`audit_logs.summary`
  都是"写入时语言"的快照，切到英文后旧记录仍显示中文，这是 P6 的既定设计，不重写历史。

### 4.10 用户偏好持久化

**一期（推荐先做）**：仅 `localStorage`，零迁移。
**二期**：`users.language VARCHAR(8) NULL`（Alembic 迁移 + `UserOut`/`PATCH /api/users/{id}` 支持本人修改），实现跨设备一致。注意：按现有权限规则，本人可改的字段白名单要加 `language`（仅本人，见 `api/v1/users.py` 的 403 逻辑）。

---

## 5. 迁移分批计划

排序原则：**先基础设施 → 再高频入口 → 标注页（最大）→ 资源页 → 新增功能 → 后台 → 后端 → 收尾**。

| 批次 | 范围 | 条数 | 改动文件 | 参考工时 |
|---|---|---:|---:|---:|
| **P0 基础设施** ✅ | i18n init、`I18nProvider`、语言切换入口（header + 登录页）、antd/dayjs/`<html lang>` 联动、门禁脚本 | ~30 | 6 | 已完成 |
| **P1 高频入口** ✅ | `header` + `settings-modal`(5)、`login/register/reset-password`、`global-error-boundary`、`common`(6)、`notifications-reducer`（105 条 message） | 286 key | 20 | 已完成 |
| **P2 资源域** ✅ | `projects-page`、`project-page`、`tasks-page`、`task-page`、`jobs-page`、`job-item`、`create-task/project/job`、`import/export-*`、`requests-page` | ~600 | ~60 | 3 天 |
| **P3 标注页** ✅ | `components/annotation-page` + `containers/annotation-page` + `labels-editor` + `aihub-canvas` 画布文本 | ~700 | ~80 | 3.5 天 |
| **P4 新增功能** ✅ | `trainings-page`、`models-page`、`model-runner-modal`、`storage`、`file-manager`、`shortcuts-dialog` | ~250 | ~25 | 1.5 天 |
| **P5 管理后台** ✅ | `src/admin/**`（170 条）+ 双语邮件模板编辑 | ~180 | ~15 | 1.5 天 |
| **P6 后端** ✅ | `api/v1`(214) + `services`(256) + `schemas/models`(30) + 邮件模板 | ~500 | ~45 | 2.5 天 |
| **P7 收尾** ✅ | 全量残留扫描（88 处→0）、`i18n-ignore` 豁免、动态 key 判定、双语截图回归、文档 | 88 处 | 34 | 已完成 |
| **P8 免刷新切换** ✅ | 消除模块级 `i18n.t` 求值（296 处 / 34 文件 → 0）：快捷键工厂化、筛选器配置工厂化、CSV 列工厂化、`draw-shape-popover` 标题、`request-card` 映射表改存 key、`SERVER_UNAVAILABLE_COMPONENT` 改函数组件 | 296 处 | 45 | 已完成 |
| **合计** | | **~2167 + 617** | **~260** | **~15.5 天** |

> 工时是"一人专注"的粗估，不含翻译审校往返。若启用 §6.4 的上游英文回填，P2/P3 可压缩约 30–40%。

**每批的完成定义（DoD）**
1. 该批目录 `i18n_scan.py` 中文命中降为 0（白名单除外）。
2. 中英双语截图人工过一遍（或脚本对比关键页文本）。
3. `npm run build` 通过、`npm run lint` 通过。
4. 该批涉及的自动化脚本/单测通过。

---

## 6. 工具链

### 6.1 抽取与同步

自研脚本（不引 `i18next-parser`，因为英文原文 key 含空格/标点，第三方解析器会二次转义）：

```
scripts/i18n-extract.mjs
  - 扫描 ui/**/*.{ts,tsx} 里的 t('...') / i18n.t('...')
  - 输出 keys 清单 → 与 locales/zh.json、en.json 做差集
  - 缺失：插入占位（value 用原文），供人工补译
  - 过期：标记未使用 key（保留 2 个版本后再删）
```

### 6.2 校验（prebuild + CI）

**P0 已落地为单个脚本 `scripts/i18n-check.mjs`**（四项检查合一，挂在 `ui/package.json` 的 `prebuild`，
`npm run build` 时先跑；也可单独 `npm run i18n:check`）。原计划的 ESLint 方案作废 —— 项目本来就没有
ESLint 配置，为一条 CJK 规则引入整套 lint 工具链不划算，独立脚本同样能卡住构建。

| 检查项 | 作用 | 失败条件 |
|---|---|---|
| `keys` | 源码里 `t('...')` / `<Trans i18nKey>` 用到的 key，`zh.json` 必须覆盖 | 缺译文 |
| `untranslated` | `zh.json` 的值不能等于 key、必须含中文 | 未翻译 / 空值 |
| `interp` | key 与译文里的 `{{变量}}` 集合必须一致 | 漏变量（会显示 `{{name}}`） |
| `cjk` | **全站 ts/tsx** 不得有中文字面量（注释、`中文` 语言项、`i18n-ignore` 豁免行除外） | 残留中文 |

另外三类 warn（不阻断）：`zh.json` 里未被源码引用的 key、`en.json` 里未被引用的 key（防词表腐烂），
以及**同一条长译文被多个 key 共用**（防"错位填充"，见 6.7）。

**P7 起 cjk 改为全量扫描**。迁移期（P0–P6）曾用 `ui/src/i18n/migrated-files.json` 清单控制范围，
P7 清零后清单已删除；若将来还有大批量未迁移的子系统，可重新引入同类机制，但**不要**让全站长期处于
"检查不通过"状态，否则门禁形同虚设。

**扫描实现要点**（改脚本时别踩）：
- 必须**逐行去掉注释再匹配 key**，否则 `i18n/index.ts` 顶部注释里的 `t('Delete the task?')`
  会被当成真实引用（P0 实际踩过）。
- 正则要同时认 `t('...')` 与 `i18n.t('...')`，且前面不能是标识符或点（否则 `format(`、`foo.t(` 误报）。
- `中文` 单独作为语言菜单项是白名单（母语写法不翻译）。
- **`i18n-ignore` 标记必须回原始文本匹配**：脚本先去注释再扫 CJK，标记本身写在注释里，
  在 `stripped` 内容里已经被抹成空格（P7 踩过，表现为"标了豁免却照样报错"）。
- **死词条判定要看字面量**：`t(枚举值)` 这类动态调用静态扫不到，若只按 `t('...')` 统计会把
  几十条在用词条报成"未被使用"。现在收集全部字符串字面量（含 `'a' + 'b'` 拼接合并），命中即不算死词条；
  运行时拼出来的（如 `shapeType.toUpperCase()`）登记在脚本顶部的 `DYNAMIC_KEYS`。

### 6.3 CJK 白名单（代替 ESLint 门禁）

~~ESLint `no-restricted-syntax`~~ → 由 6.2 的 `cjk` 检查承担。若将来补 ESLint，可把这条迁回去，
其余三项（keys / untranslated / interp）仍留在脚本里。

### 6.4 上游英文回填（提效关键）

本项目的中文是**从 `cvat-src` 同名文件逐行翻译**的（用户要求逐条对照源码）。因此：

```
scripts/i18n-backfill.mjs
  - 对 ui/src/components/**/X.tsx，找 cvat-ui/src/components/**/X.tsx
  - 对齐 JSX 结构 / 行位置，取上游英文串
  - 生成候选：{ "英文原文": "现有中文" }  → 直接进 zh.json，key 用英文
```
- 命中率预期：核心组件（labels-editor、annotation-page、tasks/projects/jobs-page）60–80%。
- 未能命中的（本项目新增：训练/模型/请求/admin/备份导入）人工写英文。
- 注意：汉化时做过"意译/合并"的地方，回填只能作候选，需人工确认。
- **实际做法**：P1–P7 全程是"人工回到同名上游文件取英文原文"，没有再写回填脚本
  （回填需要 JSX 结构对齐，命中率不稳定，人工取反而更快也更准）。这条脚本需求作废。

### 6.5 新增文案规范（写代码时照这个来）

**唯一强制规则：英文文案以 `cvat-src`（CVAT 2.84.1-alpha）为唯一真源。**

1. **上游存在的界面元素**：英文必须逐字照抄上游**同名相对路径**文件
   （本项目 `ui/src/<path>` ↔ 上游 `cvat-ui/src/<path>`），不意译、不改大小写/标点。
   写法是 `t('上游英文原文')`，`zh.json` 的 value 放中文。
2. **上游没有的（本项目新增）**：自撰英文，代码处标注 `// i18n: 上游无对应（本项目新增）`。
3. **上游有、本项目曾意译/合并的**：以上游英文为准改回来；中文译文随之调整到语义一致。
4. **严禁**：自组英文当 key、机器翻译当 key、只改中文不动英文。
5. **调用方式**：
   - 组件内 `const { t } = useTranslation()`（切语言要重渲染，必须用 hook）；
   - 组件外（action / reducer / utils / antd 静态方法）`import i18n from 'i18n'` → `i18n.t(...)`，
     或 `import { t } from 'i18n'`；
   - 句子中间夹组件用 `<Trans i18nKey='... <0></0> ...' components={[...]} />`（见 §3.2 P1 记录）。
   - **禁止在模块顶层求值**：`const X = { name: i18n.t('...') }`、`const LABELS = [i18n.t('...')]`、
     `export const config = { label: i18n.t('...') }` 这类写法在 `import` 时就算死，切语言不会变。
     改法（按场景选一种）：
     ① 常量改工厂 `const getX = (t: TFunction) => ({...})`，组件内 `useMemo(() => getX(t), [t])`；
     ② 常量只存 key，渲染处 `t(X[i])`；
     ③ 类组件/非组件模块传 `translate`（`i18n/index.ts` 导出的 `TFunction`）。
     特例：快捷键 `registerComponentShortcuts` 接受工厂，`languageChanged` 时会按新语言重建
     name/description 并重新 dispatch（见 `ui/src/actions/shortcuts-actions.ts`）。
6. **插值**：一律 `t('{{count}} objects', { count })`，不要 `t(a) + b`、不要模板串拼 key。
   中英语序不同的整句用 `<Trans>`；显示名与 URL 要拆成两个变量（`{{type}}` / `{{typePath}}`）。
7. **枚举值、URL、状态码不翻译**：它们是逻辑（比较、持久化、路由），只在显示处 `t(值)`。
   例：`StatesOrdering.ID_ASCENT = 'ID - ascent'`，渲染时 `t(StatesOrdering.ID_ASCENT)`。
   **注意门禁看不见 `t(变量)`**：`scripts/i18n-check.mjs` 只采集 `t('字面量')`。
   凡是"值稍后当 key 用"的常量 / 映射表，值必须用 `markKey('...')` 包一层
   （`ui/src/i18n/mark-key.ts`，运行时恒等函数，不改求值时机），否则缺译文不报错、
   界面静默显示英文（`Users / Datasets / Standard / Review` 就是这样漏的）。四种写法：
   - 映射表：`const COUNT_LABELS = { users: markKey('Users') }`；
   - 枚举：成员值必须是编译期常量，套不了函数调用，用**平行表**
     `export const WORKSPACE_I18N_KEYS: Record<Workspace, string> = { [Workspace.STANDARD]: markKey('Standard') }`
     —— `Record` 的键类型强制覆盖全部成员，漏一个就编译失败；
   - 当 key 用的对象键：`predefinedFilterValues = { [markKey('Assigned to me')]: '...' }`；
   - 分支字面量：`t(x ? markKey('Logo') : markKey('Favicon'))`。
   翻译**仍然必须发生在渲染时**（见第 5 条）；markKey 只解决"门禁看不见"。
8. **数据不是文案**：写进数据库再按字符串比较的值（如项目子集名 `训练/测试/验证`）不翻译，
   在该行或上一行标 `i18n-ignore`。
9. **新增 key 必须同批进 `zh.json`**，否则 `npm run build` 的 prebuild 直接失败；
   英文不要写进 `en.json`（空表示"回落 key 本身"，即英文原文）。
10. **自检**：任取一条 `t('...')`，`grep -rn "这句英文" /c/Users/LWYQ/Desktop/cvat-src/cvat-ui/src`
    应能命中；命中不到就说明要么写错了，要么是新增文案（需按第 2 条标注）。

### 6.6 新增第三种语言的流程

结构上已经是多语言（`SUPPORTED_LANGUAGES` + `resources`），加一门语言约半天：

1. `ui/src/i18n/locales/` 复制 `zh.json` 为 `xx.json`，按行翻译 value（key 不动）。
2. `i18n/index.ts`：`SUPPORTED_LANGUAGES` 加 `'xx'`，`normalizeLanguage` 认它的前缀，
   `resources` / `supportedLngs` 加该语言。
3. `utils/dayjs-wrapper.ts`：`dayjsLocaleOf` 加映射并 `import 'dayjs/locale/xx'`；
   日期格式若该语言需要不同写法，在同一个文件里按 locale 分支（不要散落到组件里）。
4. `I18nProvider`（`ui/src/index.tsx`）的 antd locale 映射加 `xx`（antd 无对应语言时回落 `enUS`）。
5. 语言菜单：`components/header/header.tsx`（用户菜单「语言 / Language」）、
   `components/signing-common/signing-layout.tsx`（登录页右上角）、
   `admin/components/Sidebar/Language.tsx` 各加一项（显示名用该语言母语写法，如 `日本語`，
   这类字面量在门禁里走 `中文` 同款白名单）。
6. `admin.html` / `index.html` 无需改；`document.title` 走 `t()` 自动跟随。
7. 跑 `node scripts/i18n-check.mjs`：新语言的值必须全部非空、`{{变量}}` 集合与 key 一致。
8. 后端若要支持：`server/app/locales/messages.py` 每条加一档、`i18n.py` 的 `SUPPORTED` 加语言、
   邮件模板 `TEMPLATES` 的 `{zh,en}` 变成三档（`default()` / `resolve()` 已按语言档取值，无需改逻辑）。

---

### 6.7 译文校对（2026-12-09 全量扫一遍的结论）

`zh.json` 的早期填充是分批批量生成的，出现过**成块的"错位填充"**：一段连续 key 里
后面的 key 被填成第一句译文。已全量校对并修完（102 处，含 1 处源码 key 被污染的 bug）。

**典型症状（下次见到直接按这个查）**
- 界面出现**同一段长中文重复多次**，或与所在位置语义完全不搭
  （例：标注操作弹窗的说明句被填成"所选操作将应用于当前对象"×5）。
- 一个**碎片句 key**（首尾带空格，如 `' Starting from frame '`）拿到一句完整译文。
- 一组同域 key 拿到同一个值（`Checkbox:` / `Values:` / `Number:` / `Text:` 全成了"复选框："）。
- 拉丁字母以外的 key 拿到不相干译文（`Track` / `Tracker` 被填成"跟踪器需要知道作业中的标注何时被重置"）。

**已固化为门禁**：`scripts/i18n-check.mjs` 的 `reused` 检查 —— 长译文（≥10 字符）被 ≥2 个 key
共用即 warn，上游本身就是单复数/同义变体的组登记在 `REUSED_ALLOW`。

**校对方法**（按顺序做，成本最低）
1. 按译文分组，看"同一值对应多个 key"的组，逐组判断是同意还是错填。
2. 按 key 长度 / 译文长度比值找离群（碎片 key 拿到长句、短 key 拿到整段）。
3. 最后把 `zh.json` 全量按插入顺序过一遍（同域 key 相邻，错位一眼能看出来）。

**仍然保持英文（有意为之）**
- action 参数名 `Distance`：它是 `parameters` 对象的键，同时被 `updateActionParameter(name, …)`
  和 `parameters.Distance` 当索引用，翻译需要额外映射层，暂按"数据键"处理（tooltip 表头已中文）。
- 日志、`cli.py`、`backup.py` 的机器可读清单：见 §6.5 末尾的既有约定。

---

## 7. 验收标准

**整体**
1. 在 header（及登录页、admin 顶栏）可切换中文/English，刷新后保持，`localStorage` 有记录。
2. 切换后 **antd 分页/日期选择器、dayjs 相对时间、`<html lang>`** 同步变化。
3. 英文模式下，主路径无中文残留：登录 → 项目列表 → 任务详情 → 标注页（含画布提示）→ 导入导出弹窗 → 训练/模型 → 请求页 → `/admin` 五个页签。
4. 后端：`Accept-Language: en` 时，404/403/400（含备份拒收、训练失败）返回英文；`zh` 返回中文；不带该头默认中文。
5. 邮件：英文用户收到英文模板，中文用户收到中文。
6. 门禁脚本全部通过（`node scripts/i18n-check.mjs`，含 keys/untranslated/interp/cjk 四项）。
7. **切换语言不刷新页面**：标注页 中→英→中 后，`Shift+?` 快捷键弹窗名称、绘制形状弹窗标题立即变化，
   且未保存的标注不丢失（P8 验收）。

**回归手段**
- 复用现有无头浏览器脚本 `.workbuddy/tmp/pw/probe.js`（cookie 注入 + pageerror 收集 + 截图），扩展 `LANG=en` 参数，对 8 个关键路由跑双语快照，比对 `body.innerText` 是否含 CJK。
- 标注页需额外检查画布内文本（canvas 上绘制的提示不在 DOM 里，靠截图人工确认）。

**P7 验收结果（2026-12-09）**

| 项 | 结果 |
|---|---|
| 门禁 `node scripts/i18n-check.mjs` | **通过**：535 文件 / 1759 key / zh.json 1774 条，0 error、3 warn（3 条都是"译文不含中文"的纯标点/占位句，刻意如此） |
| `npx tsc --noEmit` | 通过 |
| `npm run build`（含 prebuild 门禁） | 通过 |
| 双语回归脚本 | `.workbuddy/tmp/pw/p7-regression.js`：`/tasks`、`/projects`、`/jobs`、`/requests`、`/models`、`/trainings`、`/profile`、`/tasks/10`、`/admin` 共 9 条路由 × 中英各 1 次；英文模式下仅 2 处中文，且都是**落库的历史文案**（请求卡片"已导出 48 帧、101 个框"、审计日志"清理 0 条"），符合 P6 既定设计 |
| 标注页（canvas 文本） | `p7-annotation.js` + 截图：英文模式下 DOM 与画布（`POLYGON SHAPE` 等）均无中文 |
| antd / dayjs / `<html lang>` | 分页器 en=`10 / page`、zh=`10 条/页`；`<html lang>` = `en` / `zh-CN` |
| 后端 | `/api/tasks/99999`：默认 `任务不存在`、`X-Locale: en` / `Accept-Language: en` → `Task not found`、`X-Locale` 能覆盖 `Accept-Language` |
| 后台配置项 label | `site_name`：en=`Site name`、zh=`站点全称` |
| 邮件模板 | 4 个模板均返回 `locales.{zh,en}`；`/preview?locale=en` 主题 `Confirm your email address` 且正文无中文；`locale=zh` 正常 |

日期格式说明：预期中的 `utils/format-date.ts` 收敛**没有做**，也不需要 —— 上游本来就用
dayjs 的 `format('MMM Do YYYY HH:mm')` 之类，跟着 `dayjs.locale()` 自动切换语言，不存在硬编码中文格式。

**P8 验收结果（2026-12-09，修复"切语言不刷新文案不变"）**

| 项 | 结果 |
|---|---|
| 模块级 `i18n.t` 静态扫描（TypeScript AST，`.workbuddy/tmp/scan-module-i18n.cjs`） | 修复前 296 处 / 34 文件 → **0 处 / 0 文件**（剩余 737 处 `i18n.t(` 全在函数/action 内，属运行时求值） |
| 无刷新切换（中→英→中，`/tasks/10/jobs/10`） | 页面标记存活、URL 不变、对象数 1→1（标注未丢）；`<html lang>` `zh-CN`→`en`→`zh-CN` |
| 快捷键弹窗（`F1` / `Shift+?`，翻遍全部分页） | zh：含"显示快捷键""顺时针旋转"；en：含 "Show shortcuts""Rotate clockwise" 且**无一个汉字**；切回 zh 全部复原 |
| 绘制形状弹窗 | zh："绘制新矩形"；en："Draw new rectangle" 且无中文；切回 zh 复原 |
| `npx tsc --noEmit` / `npm run build` / `npm run i18n:check` | 全部通过（门禁 1754 key、0 error、3 warn） |
| lint | 项目**无 eslint 配置**、`package.json` 无 `lint` 脚本，未跑（P7 结论同） |

---

## 8. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 与 CVAT 上游同步时 diff 冲突 | 高（长期） | 英文原文 key 只包一层 `t()`；迁移单独 commit 并在文件头加 `// i18n: migrated` 标记；同步时按标记跳过 |
| 英文原文 key 因句子微调而失效 | 中 | 旧 key 保留 1–2 个版本；`fallbackLng` + `saveMissing` 开发期打 warn |
| 字符串拼接/复数错误 | 中 | 全部改 `{{count}}` 插值；英文补 `_one/_other`；不允许 `t(a) + b` |
| 句子中夹组件（`<a>`、`<Text>`） | 中（上游大量） | 用 `<Trans>`；复杂句子允许拆成两段翻译 |
| reducer 里翻译导致语言切换后旧通知不重译 | 低 | 可接受；如需彻底，二期改 `NotificationState` 为 `{key, params}` |
| 后端 `detail` 变英文影响既有脚本/测试 | 中 | 默认语言仍为中文；测试断言改为读 key 或带 `Accept-Language: zh` |
| `packages` 库被其他宿主复用 | 中 | 库不 init i18n，只抛 key（§4.6） |
| admin 与主站语言不同步 | 低 | 共用同一个 localStorage 键 + 同一次 `storage` 事件监听 |
| 文案量大导致后期疲劳、质量下滑 | 高 | 按 P1–P6 分批、每批独立验收；先做 P0 门禁，让"新增不写中文"从第一天生效 |
| 日期/数字格式硬编码（`YYYY年MM月DD日`） | 中 | 统一收敛到 `utils/format-date.ts`，P1 一并处理 |

---

## 9. 里程碑

| 里程碑 | 内容 | 出口条件 |
|---|---|---|
| M1 | P0 完成 | 能切语言，antd/dayjs 跟随，门禁脚本可跑 |
| M2 | P1 完成 | 登录 + 导航 + 通知双语可用 |
| M3 | P2+P3 完成 | 标注主流程双语可用（最大里程碑） |
| M4 | P4+P5 完成 | 训练/模型/后台双语可用 |
| M5 ✅ | P6+P7 完成 | 后端消息/邮件双语，全量残留清零 |

建议节奏：M1–M2 连续做（基础设施与首批必须一起交付，否则门禁无意义）；M3 单独评审一次（标注页改动面最大，回归成本高）。

---

## 10. 已确认决策（2026-12-09）

| # | 决策点 | 结论 | 落地影响 |
|---|---|---|---|
| 1 | key 形态 | **英文原文作 key** | 全仓 `t('Delete the task?')`；`zh.json` 为"英文→中文"对照表；`keySeparator: false` 必须设 |
| 2 | 默认语言 | **固定中文** | 检测顺序：`localStorage` → `'zh'`；`navigator.language` 不参与自动切换，只作为"英文系统用户"的显式切换依据不启用。**`fallbackLng: 'en'`**（不能是 zh，见 §3.2 P0 记录） |
| 3 | 后端范围 | **本期一起做** | P6 不延后；`api/v1` 214 条 `HTTPException` 全部改为 `api_error(key)` |
| 4 | 通知状态是否存 key | 二期 | 本期在生成处 `i18n.t()`；`NotificationState.message` 类型不变 |
| 5 | `users.language` 字段 | 二期 | 本期仅 `localStorage`，不动数据库 |

据此对 §5 的调整：P0 的"语言检测"简化为"localStorage 优先、默认 zh"，**不做浏览器语言嗅探**；P6 与 P5 可并行（互不依赖）。

---

## 附：立即可以开始的第一步

1. `npm i i18next react-i18next`（`ui/package.json`）。
2. 建 `ui/src/i18n/{index.ts,locales/en.json,locales/zh.json}`，先只装 `common` 的 20 条。
3. 改 `index.tsx` 的 `ConfigProvider` 与 `dayjs-wrapper.ts` 为动态语言。
4. header 用户菜单加「语言 / Language」。
5. 跑通"切到 English → 全站变英文（仅已迁移的 20 条）"，作为 P0 验收。
