import { useEffect, useState } from 'react';
import { Layout, Typography, Tag, Space, Card } from 'antd';
import { fetchApiInfo, type ApiInfo } from 'aihub-core';

const { Header, Content, Footer } = Layout;

export default function App() {
  const [info, setInfo] = useState<ApiInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchApiInfo()
      .then(setInfo)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Header style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <Typography.Title level={3} style={{ color: '#fff', margin: 0 }}>
          AIHUB
        </Typography.Title>
        <Tag color={info?.status === 'ok' ? 'green' : 'red'}>
          {error ? '后端未连接' : info ? info.status : '检测中...'}
        </Tag>
      </Header>
      <Content style={{ padding: 24 }}>
        <Card title="P0 脚手架" style={{ maxWidth: 640 }}>
          <Space direction="vertical">
            <Typography.Text>
              平台定位：图片标注 + YOLO 训练一体化平台（标注界面 1:1 仿造 CVAT）
            </Typography.Text>
            <Typography.Text type="secondary">
              {info
                ? `后端已连接：${info.service} v${info.version} @ ${info.time}`
                : error
                  ? `后端连接失败：${error}（请先启动 npm run dev:server）`
                  : '正在请求后端 /api/health ...'}
            </Typography.Text>
          </Space>
        </Card>
      </Content>
      <Footer style={{ textAlign: 'center' }}>
        AIHUB · React + NestJS · RustFS · PostgreSQL
      </Footer>
    </Layout>
  );
}
