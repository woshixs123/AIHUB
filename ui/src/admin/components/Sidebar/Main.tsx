// 移植自上游 frontend/src/components/Sidebar/Main.tsx。
// 兼容适配：上游用 TanStack Router 的 useRouterState 判断当前页并 <Link> 跳转；
// 本后台是单页（五个页签），用 hash + 受控 active 实现同样的高亮与跳转，DOM 结构不变。

import type { LucideIcon } from 'lucide-react';

import {
    SidebarGroup,
    SidebarGroupContent,
    SidebarMenu,
    SidebarMenuButton,
    SidebarMenuItem,
    useSidebar,
} from '@admin/components/ui/sidebar';

export type Item = {
    icon: LucideIcon;
    title: string;
    key: string;
};

interface MainProps {
    items: Item[];
    active: string;
    onSelect: (key: string) => void;
}

export function Main({ items, active, onSelect }: MainProps) {
    const { isMobile, setOpenMobile } = useSidebar();

    const handleMenuClick = (key: string) => {
        onSelect(key);
        if (isMobile) {
            setOpenMobile(false);
        }
    };

    return (
        <SidebarGroup>
            <SidebarGroupContent>
                <SidebarMenu>
                    {items.map((item) => {
                        const isActive = active === item.key;

                        return (
                            <SidebarMenuItem key={item.key}>
                                <SidebarMenuButton
                                    tooltip={item.title}
                                    isActive={isActive}
                                    asChild
                                >
                                    <a
                                        href={`#${item.key}`}
                                        onClick={(event) => {
                                            event.preventDefault();
                                            handleMenuClick(item.key);
                                        }}
                                    >
                                        <item.icon />
                                        <span>{item.title}</span>
                                    </a>
                                </SidebarMenuButton>
                            </SidebarMenuItem>
                        );
                    })}
                </SidebarMenu>
            </SidebarGroupContent>
        </SidebarGroup>
    );
}
