import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import ReactMarkdown from 'react-markdown';
import zh from './i18n/locales/zh.json';
import { getLanguage } from './i18n/language';
import './document-reader.scss';

interface Page {
    markdown: string;
    pages: number;
    page: number;
}

const license = document.documentElement.dataset.document === 'license';
const query = new URLSearchParams(location.search);
const override = query.get('lang');
const language = override === 'zh' || override === 'en' ? override : getLanguage();
const english = language === 'en';
const t = (key: keyof typeof zh): string => english ? key : zh[key];
const title = license ? t('License and Acknowledgements') : t('Changelog');
document.documentElement.lang = english ? 'en' : 'zh-CN';
document.title = 'AIHUB · ' + title;
const current = Number(query.get('page'));
const page = !license && Number.isSafeInteger(current) && current > 0 ? current : 1;
function readerLink(lang: string, number: number): string {
    return '?lang=' + lang + (number > 1 ? '&page=' + number : '');
}

const url = license ? '/api/server/license?lang=' + language :
    '/api/server/changelog' + readerLink(language, page) + '&page_size=10';

function DocumentReader(): JSX.Element {
    const [result, setResult] = useState<Page | null>(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        const controller = new AbortController();
        fetch(url, { signal: controller.signal })
            .then(async (response) => {
                if (!response.ok) throw Error(response.statusText);
                const data: Page = license ?
                    { markdown: await response.text(), pages: 1, page: 1 } :
                    await response.json();
                if (!controller.signal.aborted) setResult(data);
            }).catch(() => {
                if (!controller.signal.aborted) setFailed(true);
            });
        return () => controller.abort();
    }, []);

    return (
        <main>
            <header>
                <strong>AIHUB</strong>
                <h1>{title}</h1>
                <nav className='languages' aria-label={t('Language')}>
                    {/* i18n-ignore 语言名称始终使用各自的母语 */}
                    <a lang='zh-CN' href={readerLink('zh', page)} aria-current={!english ? 'page' : undefined}>中文</a>
                    <a lang='en' href={readerLink('en', page)} aria-current={english ? 'page' : undefined}>English</a>
                </nav>
            </header>
            {failed && (
                <section role='alert'>
                    <p>{t('Could not load this page.')}</p>
                    <a href={location.href}>{t('Retry')}</a>
                    {page > 1 && <a href={readerLink(language, 1)}>{t('First page')}</a>}
                </section>
            )}
            {!failed && !result && <p role='status'>{t('Loading…')}</p>}
            {result && (
                <>
                    <article>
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
                    {!license && <nav aria-label={title}>
                        <a href={page > 1 ? readerLink(language, page - 1) : undefined} aria-disabled={page === 1}>
                            {t('Previous')}
                        </a>
                        <span>{page} / {result.pages}</span>
                        <a href={page < result.pages ? readerLink(language, page + 1) : undefined} aria-disabled={page === result.pages}>
                            {t('Next page')}
                        </a>
                    </nav>}
                </>
            )}
        </main>
    );
}

createRoot(document.getElementById('root')!).render(<DocumentReader />);
