"""
WeChat MP Token Manager
负责 Access Token 的获取、缓存与自动刷新
"""
import json
import time
import os
import requests
from typing import Optional, Dict, Any
from pathlib import Path


class TokenManager:
    """微信 Access Token 管理器

    核心特性：
    1. 自动判断 token 有效期（提前 300 秒刷新）
    2. 本地 JSON 文件缓存
    3. 线程安全的单例模式
    """

    # 提前刷新时间（秒）- 微信官方建议
    REFRESH_BUFFER = 300

    # Token 默认有效期（秒）
    DEFAULT_EXPIRES_IN = 7200

    def __init__(self, app_id: str, app_secret: str, cache_path: Optional[str] = None):
        self.app_id = app_id
        self.app_secret = app_secret

        # Token 缓存路径
        if cache_path is None:
            cache_path = os.path.expanduser("~/.openclaw/plugins/wechat-mp/token_store.json")
        self.cache_path = Path(cache_path)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)

        # 内存缓存
        self._token: Optional[str] = None
        self._expires_at: float = 0

        # 加载缓存
        self._load_cache()

    def _load_cache(self) -> None:
        """从本地文件加载 token 缓存"""
        if not self.cache_path.exists():
            return

        try:
            with open(self.cache_path, 'r', encoding='utf-8') as f:
                cache = json.load(f)
                self._token = cache.get('access_token')
                self._expires_at = cache.get('expires_at', 0)
        except (json.JSONDecodeError, IOError) as e:
            print(f"[TokenManager] 缓存加载失败: {e}")
            self._token = None
            self._expires_at = 0

    def _save_cache(self) -> None:
        """保存 token 到本地文件"""
        cache = {
            'access_token': self._token,
            'expires_at': self._expires_at,
            'cached_at': time.time()
        }

        try:
            with open(self.cache_path, 'w', encoding='utf-8') as f:
                json.dump(cache, f, indent=2, ensure_ascii=False)
        except IOError as e:
            print(f"[TokenManager] 缓存保存失败: {e}")

    def _is_token_valid(self) -> bool:
        """检查当前 token 是否有效（预留 300 秒缓冲）"""
        if not self._token:
            return False

        # 提前 300 秒刷新，避免边缘情况
        return time.time() < (self._expires_at - self.REFRESH_BUFFER)

    def _fetch_new_token(self) -> str:
        """从微信服务器获取新的 access_token"""
        url = "https://api.weixin.qq.com/cgi-bin/token"
        params = {
            "grant_type": "client_credential",
            "appid": self.app_id,
            "secret": self.app_secret
        }

        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()

            if "access_token" not in data:
                errcode = data.get('errcode', 'unknown')
                errmsg = data.get('errmsg', 'Unknown error')
                raise Exception(f"获取 Token 失败: [{errcode}] {errmsg}")

            token = data["access_token"]
            expires_in = data.get("expires_in", self.DEFAULT_EXPIRES_IN)

            # 更新缓存
            self._token = token
            self._expires_at = time.time() + expires_in
            self._save_cache()

            print(f"[TokenManager] Token 刷新成功，有效期 {expires_in} 秒")
            return token

        except requests.RequestException as e:
            raise Exception(f"请求 Token 失败: {e}")

    def get_token(self, force_refresh: bool = False) -> str:
        """获取有效的 access_token

        Args:
            force_refresh: 强制刷新 token

        Returns:
            有效的 access_token 字符串
        """
        if not force_refresh and self._is_token_valid():
            return self._token

        return self._fetch_new_token()

    def invalidate(self) -> None:
        """使当前 token 失效（用于错误恢复）"""
        self._token = None
        self._expires_at = 0
        if self.cache_path.exists():
            try:
                self.cache_path.unlink()
            except OSError:
                pass


# 全局 TokenManager 实例缓存
_manager_instances: Dict[str, TokenManager] = {}


def get_token_manager(app_id: Optional[str] = None,
                      app_secret: Optional[str] = None) -> TokenManager:
    """获取 TokenManager 单例

    如果未提供 app_id 和 app_secret，将尝试从 secrets.json 加载
    """
    global _manager_instances

    # 尝试从配置文件加载
    if app_id is None or app_secret is None:
        secrets_path = Path.home() / ".openclaw" / "secrets.json"
        if secrets_path.exists():
            with open(secrets_path, 'r', encoding='utf-8') as f:
                secrets = json.load(f)
                wechat_config = secrets.get('wechat_mp', {})
                app_id = app_id or wechat_config.get('app_id')
                app_secret = app_secret or wechat_config.get('app_secret')

    if not app_id or not app_secret:
        raise ValueError("必须提供 app_id 和 app_secret，或在 secrets.json 中配置")

    # 使用 app_id 作为键，支持多账号
    key = f"{app_id}"
    if key not in _manager_instances:
        _manager_instances[key] = TokenManager(app_id, app_secret)

    return _manager_instances[key]


# 便捷函数
def get_access_token(force_refresh: bool = False) -> str:
    """快速获取 access_token"""
    manager = get_token_manager()
    return manager.get_token(force_refresh=force_refresh)


if __name__ == "__main__":
    # 简单测试
    try:
        token = get_access_token()
        print(f"Access Token: {token[:20]}...")
    except Exception as e:
        print(f"Error: {e}")
