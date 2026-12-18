// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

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
    ResourceSelectionInfo,
} from 'components/resource-sorting-filtering';
import { CombinedState, ModelsQuery } from 'reducers';
import { usePlugins } from 'utils/hooks';
import dimensions from 'utils/dimensions';
import {
    localStorageRecentKeyword, localStorageRecentCapacity, getConfig,
} from './models-filter-configuration';

const SHOW_MODEL_IMPORT = false;

const FilteringComponent = ResourceFilterHOC(
    getConfig, localStorageRecentKeyword, localStorageRecentCapacity,
);

interface VisibleTopBarProps {
    onApplyFilter(filter: string | null): void;
    onApplySorting(sorting: string | null): void;
    onApplySearch(search: string | null): void;
    query: ModelsQuery;
    selectedCount: number;
    onSelectAll: () => void;
    onImportModel: () => void;
}

export default function TopBarComponent(props: Readonly<VisibleTopBarProps>): JSX.Element {
    const {
        query, onApplyFilter, onApplySorting, onApplySearch, selectedCount, onSelectAll,
        onImportModel,
    } = props;
    const { t } = useTranslation();
    const [visibility, setVisibility] = useState(defaultVisibility);
    // 加号弹出的按钮列（照项目页），点里面的按钮后要自己收起
    const [importOpen, setImportOpen] = useState(false);
    const plugins = usePlugins((state: CombinedState) => state.plugins.components.modelsPage.topBar.items, props);
    const controls = [];
    if (plugins.length) {
        controls.push(
            ...plugins.map(({ component: Component }, index) => (
                <Component key={index} targetProps={props} />
            )),
        );
    }

    return (
        <Row className='cvat-models-page-top-bar' justify='center' align='middle'>
            <Col {...dimensions}>
                <div className='cvat-models-page-filters-wrapper'>
                    <div>
                        <Input.Search
                            enterButton
                            onSearch={(phrase: string) => {
                                onApplySearch(phrase);
                            }}
                            defaultValue={query.search || ''}
                            className='cvat-models-page-search-bar'
                            placeholder={t('Search ...')}
                        />
                        <ResourceSelectionInfo selectedCount={selectedCount} onSelectAll={onSelectAll} />
                    </div>
                    <div>
                        <SortingComponent
                            visible={visibility.sorting}
                            onVisibleChange={(visible: boolean) => (
                                setVisibility({ ...defaultVisibility, sorting: visible })
                            )}
                            defaultFields={query.sort?.split(',') || []}
                            sortingFields={['Name', 'Provider', 'Kind', 'Owner', 'ID', 'Created date']}
                            fieldLabels={{
                                Name: t('Name'),
                                Provider: t('Provider'),
                                Kind: t('Kind'),
                                Owner: t('Owner'),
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
                        {SHOW_MODEL_IMPORT && <Popover
                            destroyTooltipOnHide
                            trigger={['click']}
                            open={importOpen}
                            onOpenChange={setImportOpen}
                            // 见 trainings-page/top-bar.tsx 的同名注释：与上游一致落在
                            // 按钮下方，箭头居中正对按钮。
                            placement='bottom'
                            overlayInnerStyle={{ padding: 0 }}
                            content={(
                                <div className='cvat-models-page-control-buttons-wrapper'>
                                    <Button
                                        id='cvat-import-model-button'
                                        className='cvat-import-model-button'
                                        type='primary'
                                        onClick={() => {
                                            setImportOpen(false);
                                            onImportModel();
                                        }}
                                        icon={<PlusOutlined />}
                                    >
                                        {t('Import model')}
                                    </Button>
                                </div>
                            )}
                        >
                            <Button
                                type='primary'
                                className='cvat-import-model-dropdown'
                                icon={<PlusOutlined />}
                            />
                        </Popover>}
                    </div>
                </div>
                {controls}
            </Col>
        </Row>
    );
}
