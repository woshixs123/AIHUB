// 移植自上游 frontend/src/components/Sidebar/AppSidebar.tsx。
// 兼容适配：导航项换成 AIHUB 后台的五个页签；user 由外层传入（本项目没有 react-query 的 useAuth）；
// Sidebar 结构、collapsible="icon"、Logo variant="responsive"、页脚「外观 + 用户」的顺序与上游一致。

import { LayoutDashboard, Mail, Palette, ScrollText, Users } from 'lucide-react';

import { SidebarAppearance } from '@admin/components/Appearance';
import { Logo } from '@admin/components/Logo';
import {
    Sidebar,
    SidebarContent,
    SidebarFooter,
    SidebarHeader,
} from '@admin/components/ui/sidebar';
import { type Item, Main } from './Main';
import { User } from './User';

export const adminItems: Item[] = [
    { icon: LayoutDashboard, title: '概览', key: 'overview' },
    { icon: Users, title: '账号与权限', key: 'account' },
    { icon: Mail, title: '邮件服务', key: 'mail' },
    { icon: Palette, title: '站点与品牌', key: 'branding' },
    { icon: ScrollText, title: '审计日志', key: 'audit' },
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
                <SidebarAppearance />
                <User user={user} onOpenAccount={() => onSelect('account')} />
            </SidebarFooter>
        </Sidebar>
    );
}

export default AppSidebar;
