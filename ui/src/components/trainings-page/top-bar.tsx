// 训练页顶栏：搜索 / 排序 / 筛选 / 添加。结构照 tasks-page/top-bar.tsx。

import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Row, Col } from 'antd/lib/grid';
import Input from 'antd/lib/input';
import Button from 'antd/lib/button';
import Popover from 'antd/lib/popover';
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
    // 没有 CUDA 时禁用入口（见 trainings-page.tsx 的红告警）
    disabled?: boolean;
    onCreateTraining: () => void;
    onApplyFilter(filter: string | null): void;
    onApplySorting(sorting: string | null): void;
    onApplySearch(search: string | null): void;
}

export default function TopBarComponent(props: Readonly<Props>): JSX.Element {
    const {
        query, disabled, onCreateTraining, onApplyFilter, onApplySorting, onApplySearch,
    } = props;
    const { t } = useTranslation();
    const [visibility, setVisibility] = useState(defaultVisibility);
    // 加号弹出的按钮列（照项目页），点里面的按钮后要自己收起
    const [createOpen, setCreateOpen] = useState(false);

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
                    {/* 与项目页一致（cvat-ui/projects-page/top-bar.tsx）：顶栏只放一个
                        加号按钮，点开是一列带阴影的主按钮。
                        「导入模型」不在训练页——它属于模型页（见 models-page/top-bar.tsx）。 */}
                    <Popover
                        destroyTooltipOnHide
                        trigger={['click']}
                        open={createOpen}
                        onOpenChange={setCreateOpen}
                        // 上游（projects-page/top-bar.tsx）不写 placement，靠 antd 默认 top
                        // 在上方空间不足时翻转到按钮下方。这里显式写 bottom 是同一个结果，
                        // 差别只在箭头：bottom 下箭头落在弹层正中、正对按钮（bottomRight
                        // 会把箭头推到右边缘，看着像指偏了）。
                        placement='bottom'
                        overlayInnerStyle={{ padding: 0 }}
                        content={(
                            <div className='cvat-trainings-page-control-buttons-wrapper'>
                                <Button
                                    id='cvat-create-training-button'
                                    className='cvat-create-training-button'
                                    type='primary'
                                    onClick={() => {
                                        setCreateOpen(false);
                                        onCreateTraining();
                                    }}
                                    icon={<PlusOutlined />}
                                >
                                    {t('Create a new training')}
                                </Button>
                            </div>
                        )}
                    >
                        <Button
                            type='primary'
                            className='cvat-create-training-dropdown'
                            icon={<PlusOutlined />}
                            disabled={disabled}
                        />
                    </Popover>
                </div>
            </Col>
        </Row>
    );
}
