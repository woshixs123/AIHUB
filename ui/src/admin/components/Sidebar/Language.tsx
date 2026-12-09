// 侧栏语言切换。
//
// i18n: 上游无对应（本项目新增）——CVAT 没有语言切换，上游 full-stack 模板也没有；
// 位置与结构对齐本目录的 Appearance.tsx（SidebarMenuButton + DropdownMenu），
// 让侧栏底部保持「语言 / 外观 / 用户」三段。
//
// 两个语言项固定用各自的母语写法（中文 / English），不随界面语言变化：
// 否则英文界面下把「中文」译成 Chinese，用户反而找不到自己的语言。

import { Languages } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from '@admin/components/ui/dropdown-menu';
import {
    SidebarMenuButton,
    SidebarMenuItem,
    useSidebar,
} from '@admin/components/ui/sidebar';
import { type Language, getLanguage, setLanguage } from 'i18n';

export function SidebarLanguage() {
    const { t } = useTranslation();
    const { isMobile } = useSidebar();
    const [language, setLocalLanguage] = useState<Language>(getLanguage());

    const choose = (next: Language) => {
        setLanguage(next);
        setLocalLanguage(next);
    };

    return (
        <SidebarMenuItem>
            <DropdownMenu modal={false}>
                <DropdownMenuTrigger asChild>
                    <SidebarMenuButton tooltip={t('Language')} data-testid='language-button'>
                        <Languages className='size-4 text-muted-foreground' />
                        <span>{t('Language')}</span>
                        <span className='sr-only'>{t('Switch language')}</span>
                    </SidebarMenuButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent
                    side={isMobile ? 'top' : 'right'}
                    align='end'
                    className='w-(--radix-dropdown-menu-trigger-width) min-w-56'
                >
                    <DropdownMenuItem data-testid='language-zh' onClick={() => choose('zh')}>
                        {'中文'}
                        {language === 'zh' ? <span className='ml-auto'>✓</span> : null}
                    </DropdownMenuItem>
                    <DropdownMenuItem data-testid='language-en' onClick={() => choose('en')}>
                        {'English'}
                        {language === 'en' ? <span className='ml-auto'>✓</span> : null}
                    </DropdownMenuItem>
                </DropdownMenuContent>
            </DropdownMenu>
        </SidebarMenuItem>
    );
}

export default SidebarLanguage;
