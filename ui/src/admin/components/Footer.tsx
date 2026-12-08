// 移植自上游 frontend/src/components/Common/Footer.tsx。
// 兼容适配：上游底部是 FastAPI 的社交链接（GitHub/X/LinkedIn），
// 本项目没有对外社交账号，改为显示站点名 + 版本 + 返回主站入口，
// 布局（border-t / py-4 px-6 / sm:flex-row 两端对齐）与上游一致。

interface FooterProps {
    appName: string;
    version: string;
}

export function Footer({ appName, version }: FooterProps) {
    const currentYear = new Date().getFullYear();

    return (
        <footer className='border-t py-4 px-6'>
            <div className='flex flex-col items-center justify-between gap-4 sm:flex-row'>
                <p className='text-muted-foreground text-sm'>
                    {appName} 管理后台 · v{version} · {currentYear}
                </p>
                <div className='flex items-center gap-4'>
                    <a
                        href='/'
                        className='text-muted-foreground hover:text-foreground text-sm transition-colors'
                    >
                        返回主站
                    </a>
                </div>
            </div>
        </footer>
    );
}
