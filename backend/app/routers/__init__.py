"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import handover, resource

# 专属领域路由先注册，避免 /api/{module} 动态路径抢先匹配固定动作路径。
ROUTERS = [handover, resource]
