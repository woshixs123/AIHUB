// 训练页顶栏：搜索 / 排序 / 筛选 / 添加。结构照 tasks-page/top-bar.tsx。

import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Row, Col } from 'antd/lib/grid';
import Input from 'antd/lib/input';
import Button from 'antd/lib/button';
import { PlusOutlined } from '@ant-design/icons';
import {
    SortingComponent,
    ResourceFilterHOC,
    defaultVisibility,
} from 'components/resource-sorting-filtering';
import dimensions from 'utils/dimensions';
import { TrainingsQuery } from 'reducers';
import {
    localStorageRecentKeyword, localStorageRecentCapacity, getConfig,
} from './trainings-filter-configuration';

const FilteringComponent = ResourceFilterHOC(
    getConfig, localStorageRecentKeyword, localStorageRecentCapacity,
);

interface Props {
    query: TrainingsQuery;
    onCreateTraining: () => void;
    onApplyFilter(filter: string | null): void;
    onApplySorting(sorting: string | null): void;
    onApplySearch(search: string | null): void;
}

export default function TopBarComponent(props: Readonly<Props>): JSX.Element {
    const {
        query, onCreateTraining, onApplyFilter, onApplySorting, onApplySearch,
    } = props;
    const { t } = useTranslation();
    const [visibility, setVisibility] = useState(defaultVisibility);

    return (
        <Row className='cvat-trainings-page-top-bar' justify='center' align='middle'>
            <Col {...dimensions}>
                <div className='cvat-trainings-page-filters-wrapper'>
                    <div>
                        <Input.Search
                            enterButton
                            onSearch={(phrase: string) => {
                                onApplySearch(phrase);
                            }}
                            defaultValue={query.search ?? ''}
                            className='cvat-trainings-page-search-bar'
                            placeholder={t('Search ...')}
                        />
                    </div>
                    <div>
                        <SortingComponent
                            visible={visibility.sorting}
                            onVisibleChange={(visible: boolean) => (
                                setVisibility({ ...defaultVisibility, sorting: visible })
                            )}
                            defaultFields={query.sort?.split(',') || []}
                            sortingFields={['Name', 'Status', 'Project', 'Base model', 'ID', 'Created date']}
                            fieldLabels={{
                                Name: t('Name'),
                                Status: t('Status'),
                                Project: t('Project'),
                                'Base model': t('Base model'),
                                'Created date': t('Created date'),
                            }}
                            onApplySorting={onApplySorting}
                        />
                        <FilteringComponent
                            value={query.filter}
                            predefinedVisible={visibility.predefined}
                            builderVisible={visibility.builder}
                            recentVisible={visibility.recent}
                            onPredefinedVisibleChange={(visible: boolean) => (
                                setVisibility({ ...defaultVisibility, predefined: visible })
                            )}
                            onBuilderVisibleChange={(visible: boolean) => (
                                setVisibility({ ...defaultVisibility, builder: visible })
                            )}
                            onRecentVisibleChange={(visible: boolean) => (
                                setVisibility({
                                    ...defaultVisibility,
                                    builder: visibility.builder,
                                    recent: visible,
                                })
                            )}
                            onApplyFilter={onApplyFilter}
                        />
                    </div>
                </div>
                <div>
                    {/* 添加 = 直接进创建页。上游创建任务页的入口也是这样（顶栏一个
                        「+」），而「导入模型」已经搬到模型页——那里才是模型的家，
                        留在训练页会让人以为训练和上传模型是同一件事。 */}
                    <Button
                        className='cvat-create-training-button'
                        type='primary'
                        onClick={onCreateTraining}
                        icon={<PlusOutlined />}
                    >
                        {t('Create a new training')}
                    </Button>
                </div>
            </Col>
        </Row>
    );
}
