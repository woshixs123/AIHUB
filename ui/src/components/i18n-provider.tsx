// antd 的 locale 跟随 i18n 语言。
//
// 放在 BrowserRouter 外层（见 src/index.tsx），因为 ConfigProvider 影响所有 antd 组件
// （分页 `10 / page`、日期选择器、空状态、Modal 按钮等）。
//
// 为什么用 useTranslation 而不是 useSelector：
// react-i18next 的 useTranslation 订阅 languageChanged 并强制重渲染，切语言时这里自动更新，
// 不必在 Redux 里再存一份语言状态（语言只属于展示层，不进领域 state）。

import React from 'react';
// 必须从 antd/lib/*（CJS 入口）导入，与项目里其它 antd 组件（antd/lib/button 等）同一个模块实例。
// 若从 'antd' 具名导入 ConfigProvider，会拿到 ESM 入口的另一份 React context，
// 组件读不到 locale —— 表现为中文界面下分页仍然 "Previous Page" / "12 / page"。
// 这是改造前就存在的问题（原 index.tsx 也是 from 'antd'），这里一并修掉。
import ConfigProvider from 'antd/lib/config-provider';
import zhCN from 'antd/lib/locale/zh_CN';
import enUS from 'antd/lib/locale/en_US';
import { useTranslation } from 'react-i18next';

interface Props {
    children: React.ReactNode;
}

function I18nProvider(props: Props): JSX.Element {
    const { children } = props;
    const { i18n } = useTranslation();
    const isEnglish = (i18n.language || 'zh').toLowerCase().startsWith('en');

    return (
        <ConfigProvider locale={isEnglish ? enUS : zhCN}>
            {children}
        </ConfigProvider>
    );
}

export default I18nProvider;
