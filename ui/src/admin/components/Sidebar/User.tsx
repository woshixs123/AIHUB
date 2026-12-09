// 移植自上游 frontend/src/components/Sidebar/User.tsx。
// 兼容适配：
//   1. 上游 user 来自 useAuth（react-query），这里由 AppSidebar 以 props 传入；
//   2. 字段名 full_name/email → 本项目的 username/email；
//   3. 上游「User Settings」指向 /settings 页；主站的个人资料页已收拢到本后台，
//      这里改为跳到「账号与权限」页签，「退出登录」回主站的 /auth/logout（复用其登出逻辑）。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { ChevronsUpDown, LogOut, UserCog } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { Avatar, AvatarFallback } from '@admin/components/ui/avatar';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@admin/components/ui/dropdown-menu';
import {
    SidebarMenu,
    SidebarMenuButton,
    SidebarMenuItem,
    useSidebar,
} from '@admin/components/ui/sidebar';
import { getInitials } from '@admin/utils';

interface UserInfoProps {
    fullName?: string;
    email?: string;
}

function UserInfo({ fullName, email }: UserInfoProps) {
    return (
        <div className='flex items-center gap-2.5 w-full min-w-0'>
            <Avatar className='size-8'>
                <AvatarFallback className='bg-zinc-600 text-white'>
                    {getInitials(fullName || 'User')}
                </AvatarFallback>
            </Avatar>
            <div className='flex flex-col items-start min-w-0'>
                <p className='text-sm font-medium truncate w-full'>{fullName}</p>
                <p className='text-xs text-muted-foreground truncate w-full'>{email}</p>
            </div>
        </div>
    );
}

interface UserProps {
    user: { username: string; email?: string | null } | null;
    onOpenAccount: () => void;
}

export function User({ user, onOpenAccount }: UserProps) {
    const { isMobile, setOpenMobile } = useSidebar();
    const { t } = useTranslation();

    if (!user) return null;

    const handleMenuClick = () => {
        if (isMobile) {
            setOpenMobile(false);
        }
    };
    const handleLogout = () => {
        // 不在这里另写一套登出：跳到主站路由，由 LogoutComponent → logoutAsync 统一处理
        // （清 redux、POST /auth/logout 删 httpOnly cookie、清 localStorage token）。
        // 后台与主站两个入口因此行为一致，只有一份实现。
        window.location.href = '/auth/logout';
    };

    return (
        <SidebarMenu>
            <SidebarMenuItem>
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <SidebarMenuButton
                            size='lg'
                            className='data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground'
                            data-testid='user-menu'
                        >
                            <UserInfo fullName={user.username} email={user.email || undefined} />
                            <ChevronsUpDown className='ml-auto size-4 text-muted-foreground' />
                        </SidebarMenuButton>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent
                        className='w-(--radix-dropdown-menu-trigger-width) min-w-56 rounded-lg'
                        side={isMobile ? 'bottom' : 'right'}
                        align='end'
                        sideOffset={4}
                    >
                        <DropdownMenuLabel className='p-0 font-normal'>
                            <UserInfo fullName={user.username} email={user.email || undefined} />
                        </DropdownMenuLabel>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                            onClick={() => {
                                onOpenAccount();
                                handleMenuClick();
                            }}
                        >
                            <UserCog />
                            {t('Accounts & permissions')}
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={handleLogout}>
                            <LogOut />
                            {t('Logout')}
                        </DropdownMenuItem>
                    </DropdownMenuContent>
                </DropdownMenu>
            </SidebarMenuItem>
        </SidebarMenu>
    );
}
