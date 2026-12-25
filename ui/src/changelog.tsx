import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import ReactMarkdown from 'react-markdown';
import zh from './i18n/locales/zh.json';
import './changelog.scss';

interface Page {
    markdown: string;
    pages: number;
    page: number;
}

function inEnglish(): boolean {
    try {
        return localStorage.getItem('aihub-language')?.startsWith('en') ?? false;
    } catch {
        return false;
    }
}

const english = inEnglish();
const t = (key: keyof typeof zh): string => english ? key : zh[key];
const title = t('Changelog');
document.documentElement.lang = english ? 'en' : 'zh-CN';
document.title = 'AIHUB · ' + title;
const current = Number(new URLSearchParams(location.search).get('page'));
const page = Number.isSafeInteger(current) && current > 0 ? current : 1;

function Changelog(): JSX.Element {
    const [result, setResult] = useState<Page | null>(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        const controller = new AbortController();
        fetch('/api/server/changelog?page=' + page + '&page_size=10', { signal: controller.signal })
            .then(async (response) => {
                if (!response.ok) throw Error(response.statusText);
                const data: Page = await response.json();
                if (!controller.signal.aborted) setResult(data);
            }).catch(() => {
                if (!controller.signal.aborted) setFailed(true);
            });
        return () => controller.abort();
    }, []);

    return (
        <main>
            <header><strong>AIHUB</strong><h1>{title}</h1></header>
            {failed && (
                <section role='alert'>
                    <p>{t('Could not load this page.')}</p>
                    <a href={location.href}>{t('Retry')}</a>
                    {page > 1 && <a href='?page=1'>{t('First page')}</a>}
                </section>
            )}
            {!failed && !result && <p role='status'>{t('Loading…')}</p>}
            {result && (
                <>
                    <article lang='zh-CN'>
                        <ReactMarkdown
                            skipHtml
                            components={{
                                img: ({ alt }) => <span>{alt}</span>,
                                a: ({ href, children }) => {
                                    const report = /^0\.0\.(10|11)beta-validation\.md$/.test(href || '');
                                    const url = report ? '/api/server/changelog/reports/' + href : href;
                                    return report || /^https?:\/\//i.test(href || '') ? (
                                        <a href={url} target='_blank' rel='noopener noreferrer'>{children}</a>
                                    ) : <span>{children}</span>;
                                },
                            }}
                        >
                            {result.markdown.replace(/^# [^\n]*\n/, '')}
                        </ReactMarkdown>
                    </article>
                    <nav aria-label={title}>
                        <a href={page > 1 ? '?page=' + (page - 1) : undefined} aria-disabled={page === 1}>
                            {t('Previous')}
                        </a>
                        <span>{page} / {result.pages}</span>
                        <a href={page < result.pages ? '?page=' + (page + 1) : undefined} aria-disabled={page === result.pages}>
                            {t('Next page')}
                        </a>
                    </nav>
                </>
            )}
        </main>
    );
}

createRoot(document.getElementById('root')!).render(<Changelog />);
