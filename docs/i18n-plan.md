# i18n 开发规范

主站 UI、管理后台、后端 API 消息、邮件模板均支持中英双语，可在界面内切换并持久化。写新文案时照此执行；`npm run build` 会跑门禁拦截不合规写法。

## 基本约定

- **key = 英文原文**，中文放 `ui/src/i18n/locales/zh.json` 的 value；`en.json` 留空表示回落到 key 本身。
- `keySeparator: false`、`nsSeparator: false`、`fallbackLng: 'en'`（不能是 zh，否则英文界面回落成中文）。
- 默认语言中文，检测顺序 `localStorage` → `zh`，不做浏览器语言嗅探。
- 后端 `X-Locale` 优先于 `Accept-Language`，默认中文。响应契约不变，仍是 `{"detail": "..."}`。
- 不翻译：用户录入内容（任务名 / 标签名 / 描述 / 标注结果）、API 枚举值、URL、状态码、日志、docstring、审计日志、写进数据库做字符串比较的值、Web Worker 内文案、CLI 输出。

## 写法规则

1. **英文以 CVAT 同名文件为唯一真源**：上游存在的界面元素逐字照抄 `cvat-ui/src/<path>`（不意译、不改大小写标点），写 `t('上游英文原文')`。上游没有的自撰英文，并标注 `// i18n: 上游无对应（本项目新增）`。自检：`grep -rn "这句英文" /c/Users/LWYQ/Desktop/cvat-src/cvat-ui/src` 应命中。
2. **组件内**用 `const { t } = useTranslation()`；组件外（action / reducer / utils / antd 静态方法）用 `import i18n from 'i18n'` 的 `i18n.t(...)`，或 `import { t } from 'i18n'`。
3. **禁止模块级求值**：`const X = { name: i18n.t('...') }` 这类在 import 时就定死，切语言不会变。改为：常量改工厂 `const getX = (t: TFunction) => ({...})`，组件内 `useMemo(() => getX(t), [t])`；或常量只存 key、渲染时 `t(X[i])`；或类组件 / 非组件模块传 `translate`。快捷键 `registerComponentShortcuts` 接受工厂，语言变化时自动重建。
4. **`t(变量)` 门禁看不见**：凡是"值稍后当 key 用"的常量或映射表，值用 `markKey('...')` 包一层：
   - 映射表 `const COUNT_LABELS = { users: markKey('Users') }`；
   - 枚举用**平行表** `Record<Enum, string>`（如 `WORKSPACE_I18N_KEYS`），键类型强制覆盖全部成员；
   - 当 key 用的对象键 `{ [markKey('Assigned to me')]: '...' }`；
   - 分支字面量 `t(x ? markKey('Logo') : markKey('Favicon'))`。
   翻译仍必须发生在渲染时，`markKey` 只解决门禁看不见的问题。
5. **插值**用 `t('{{count}} objects', { count })`，不要 `t(a) + b`、不要拼 key。中英语序不同的整句用 `<Trans i18nKey='... <0></0> ...' components={[...]} />`——自闭合子元素不会被当成 `<0>`，必须用 `components` 传节点。显示名与 URL 拆成两个变量（`{{type}}` / `{{typePath}}`），否则中文界面会拼出 `/项目s/5`。
6. **数据不是文案**：写进库再按字符串比较的值（如项目子集名 `训练/测试/验证`）不翻译，在该行或上一行标 `i18n-ignore`。
7. **新增 key 必须同批进 `zh.json`**，否则 prebuild 失败。命中不到上游的说明写错或属新增（按第 1 条标注）。

## 门禁

`npm run build` 先跑 `scripts/i18n-check.mjs`，四项检查：

| 检查 | 作用 |
|---|---|
| `keys` | 源码用到的 key，`zh.json` 必须覆盖 |
| `untranslated` | `zh.json` 的值不能等于 key、必须含中文 |
| `interp` | key 与译文的 `{{变量}}` 集合必须一致 |
| `cjk` | 全站 ts/tsx 不得有中文字面量（注释、`中文` 语言项、`i18n-ignore` 豁免行除外） |

另有非阻断 warn：未被引用的 key、同一长译文被多个 key 共用（防错位填充）。

改门禁脚本时注意：跨行 `t(\n 'key'` 要整文件去注释后再扫；正则同时认 `t('...')` 与 `i18n.t('...')` 且前面不能是标识符或点；`i18n-ignore` 标记要回原始文本匹配（去注释后标记已被抹掉）；死词条判定看全部字符串字面量（含 `'a' + 'b'` 拼接），运行时拼出来的登记在脚本顶部 `DYNAMIC_KEYS`。

## 后端

- `server/app/locales/messages.py`：`MESSAGES: {key: {zh, en}}`；`server/app/core/i18n.py`：`translate()` / `api_error()` / `api_error_from()` / `LocalizedError` / `LocaleMiddleware`。
- API 层 `api_error(status, "key", **params)`；服务层异常继承 `LocalizedError`，构造参数为 `(key, **params)`。
- `LocaleMiddleware` 是纯 ASGI 中间件，用 `ContextVar` 传语言；前端 `aihub-core/src/axios-config.ts` 与后台 `admin/api.ts` 注入 `X-Locale` 头。
- 占位符不能叫 `{locale}` / `{key}`（与函数形参冲突），用 `{lang}` / `{name}`。
- 邮件模板 `mail_tpl_<name>_<locale>_subject|_body`，`mail_template.py` 的 `TEMPLATES` 按 `{zh, en}` 分档，`render_mail` / `send_*` 带 `locale` 形参（默认取当前请求语言）。

## 加第三种语言

1. 复制 `zh.json` 为 `xx.json`，按行翻译 value，key 不动。
2. `i18n/index.ts`：`SUPPORTED_LANGUAGES` 加 `'xx'`，`normalizeLanguage` 认前缀，`resources` / `supportedLngs` 加上。
3. `utils/dayjs-wrapper.ts`：`dayjsLocaleOf` 加映射并 `import 'dayjs/locale/xx'`。
4. `I18nProvider`（`ui/src/index.tsx`）的 antd locale 映射加 `xx`（无对应则回落 `enUS`）。
5. 语言菜单三处各加一项：`components/header/header.tsx`、`components/signing-common/signing-layout.tsx`、`admin/components/Sidebar/Language.tsx`（显示名用母语写法，走白名单）。
6. 后端：`messages.py` 每条加一档、`i18n.py` 的 `SUPPORTED` 加语言、邮件模板的 `{zh,en}` 改三档。

## 常见坑

- `ConfigProvider` 必须从 `antd/lib/config-provider` 引，locale 用 `antd/lib/locale/zh_CN`——ESM 入口是另一份 React context，locale 传不进去。
- antd 与 dayjs 是两套独立开关：antd 靠 `ConfigProvider.locale`，dayjs 靠全局 `dayjs.locale()`，在 `languageChanged` 里切。
- 切语言不刷新：模块级 `i18n.t` 会失效，见写法规则第 3 条。
- FilterBuilder 外壳文案在 `qb-locale.ts`，新增语言要逐项深合并。
- 副标题与「关于」走固定 i18n 文案，不随语言切换的可编辑单值已移除。
- 长译文错位填充的表现：同一段长中文重复出现或与语义不符、碎片句 key 拿到完整译文。按译文分组查"同值多 key"即可定位。
- 已落库的历史文案（`Request.message`、`audit_logs.summary`）是写入时的语言快照，切语言后仍显示原文，属既定设计，不重写。
