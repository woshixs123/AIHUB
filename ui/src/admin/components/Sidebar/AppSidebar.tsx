// 移植自上游 frontend/src/components/Sidebar/AppSidebar.tsx。
// 兼容适配：导航项换成 AIHUB 后台的五个页签；user 由外层传入（本项目没有 react-query 的 useAuth）；
// Sidebar 结构、collapsible="icon"、Logo variant="responsive"、页脚「外观 + 用户」的顺序与上游一致。
//
// i18n: 上游无对应（本项目新增）—— 导航项 title 存英文原文，渲染处 t() 现翻
// （见 Sidebar/Main.tsx 与 app.tsx 的页头/文档标题），不在模块级写死译文。

import { LayoutDashboard, Mail, Palette, ScrollText, Users } from 'lucide-react';

import { SidebarAppearance } from '@admin/components/Appearance';
import { Logo } from '@admin/components/Logo';
import {
    Sidebar,
    SidebarContent,
    SidebarFooter,
    SidebarHeader,
} from '@admin/components/ui/sidebar';
import { markKey } from 'i18n/mark-key';
import { SidebarLanguage } from './Language';
import { type Item, Main } from './Main';
import { User } from './User';

// title 会被 Main.tsx / app.tsx 用 t(item.title) 现翻，因此用 markKey 标记，
// 让 i18n 门禁能校验这 5 个 key 是否有中文译文。
export const adminItems: Item[] = [
    { icon: LayoutDashboard, title: markKey('Overview'), key: 'overview' },
    { icon: Users, title: markKey('Accounts & permissions'), key: 'account' },
    { icon: Mail, title: markKey('Mail service'), key: 'mail' },
    { icon: Palette, title: markKey('Site & branding'), key: 'branding' },
    { icon: ScrollText, title: markKey('Audit log'), key: 'audit' },
];

interface AppSidebarProps {
    user: { username: string; email?: string | null } | null;
    active: string;
    onSelect: (key: string) => void;
}

export function AppSidebar({ user, active, onSelect }: AppSidebarProps) {
    return (
        <Sidebar collapsible='icon'>
            <SidebarHeader className='px-4 py-6 group-data-[collapsible=icon]:px-0 group-data-[collapsible=icon]:items-center'>
                <Logo variant='responsive' />
            </SidebarHeader>
            <SidebarContent>
                <Main items={adminItems} active={active} onSelect={onSelect} />
            </SidebarContent>
            <SidebarFooter>
                <SidebarLanguage />
                <SidebarAppearance />
                <User user={user} onOpenAccount={() => onSelect('account')} />
            </SidebarFooter>
        </Sidebar>
    );
}

export default AppSidebar;
