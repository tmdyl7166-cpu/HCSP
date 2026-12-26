# app/application/ 业务服务层

> 职责：把 core/engines 的能力组织成面向界面的服务，并由容器统一管理生命周期。界面只跟这一层打交道。

## 1. 结构（8 个模块）

| 文件 | 作用 |
| --- | --- |
| `service_container.py` | 服务容器：注册、惰性初始化、销毁顺序 |
| `bootstrap.py` | 启动装配：配置、日志、模型目录、授权的启动顺序 |
| `image_service.py` | 图片处理服务 |
| `video_service.py` | 视频处理服务 |
| `realtime_service.py` | 实时摄像头服务 |
| `project_service.py` | 项目与素材管理服务 |
| `artifact_service.py` | 成果导出与归档 |

## 2. 约定

- 服务之间不互相直接实例化，统一从容器取；
- 长任务不得在 UI 线程执行，交给 `core/job_scheduler.py` 的单任务队列；
- 服务方法返回结构化结果（状态、产物、指标），不返回裸布尔值。

## 3. 验证

```powershell
python -m tools.quality_gates.static_check
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite pipeline
```

## 4. 相关文档

- 服务与调度：根《逻辑设计说明书.md》§三、§四
- 接口定义：`docs/api/前后端接口文档.md`
