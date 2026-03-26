"""
WeChat MP Material Manager
负责图片上传：封面图（永久素材）和正文插图（防盗链转存）
"""
import os
import re
import time
import requests
import tempfile
import hashlib
from typing import Optional, Dict, List, Tuple
from pathlib import Path
from urllib.parse import urlparse

from token_manager import get_access_token


class MaterialManager:
    """微信素材管理器

    核心功能：
    1. upload_cover_image: 上传封面图（永久素材）
    2. upload_content_image_from_url: 防盗链图片转存
    """

    # 微信 API 地址
    UPLOAD_IMAGE_URL = "https://api.weixin.qq.com/cgi-bin/media/uploadimg"
    UPLOAD_FOREVER_MEDIA_URL = "https://api.weixin.qq.com/cgi-bin/material/add_material"

    def __init__(self):
        self._temp_dir = Path(tempfile.gettempdir()) / "wechat_mp_images"
        self._temp_dir.mkdir(exist_ok=True)

    def _download_image(self, url: str, max_retries: int = 3) -> Path:
        """下载网络图片到本地临时文件

        Args:
            url: 图片 URL
            max_retries: 最大重试次数

        Returns:
            本地文件路径
        """
        # 生成唯一文件名
        url_hash = hashlib.md5(url.encode()).hexdigest()[:12]
        parsed = urlparse(url)
        ext = Path(parsed.path).suffix or '.jpg'
        if ext.lower() not in ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp']:
            ext = '.jpg'

        local_path = self._temp_dir / f"{url_hash}{ext}"

        # 如果已存在，直接返回
        if local_path.exists():
            return local_path

        # 下载图片
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.0"
        }

        last_error = None
        for attempt in range(max_retries):
            try:
                response = requests.get(url, headers=headers, timeout=30, stream=True)
                response.raise_for_status()

                with open(local_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)

                return local_path

            except requests.RequestException as e:
                last_error = e
                if attempt < max_retries - 1:
                    time.sleep(1 * (attempt + 1))

        raise Exception(f"下载图片失败（已重试{max_retries}次）: {last_error}")

    def upload_content_image_from_url(self, url: str) -> str:
        """上传正文插图（防盗链转存）

        流程：
        1. 下载网络图片到本地
        2. 调用微信 /cgi-bin/media/uploadimg 接口
        3. 返回微信官方 mmbiz URL

        Args:
            url: 原始图片 URL

        Returns:
            微信官方的 mmbiz URL
        """
        # 下载图片
        local_path = self._download_image(url)

        # 上传到微信
        token = get_access_token()
        upload_url = f"{self.UPLOAD_IMAGE_URL}?access_token={token}"

        with open(local_path, 'rb') as f:
            files = {'media': (local_path.name, f, f'image/{local_path.suffix.lstrip(".")}')}
            response = requests.post(upload_url, files=files, timeout=60)

        data = response.json()

        if 'url' not in data:
            errcode = data.get('errcode')
            errmsg = data.get('errmsg', 'Unknown error')

            # Token 过期，刷新重试
            if errcode == 40001:
                token = get_access_token(force_refresh=True)
                upload_url = f"{self.UPLOAD_IMAGE_URL}?access_token={token}"
                with open(local_path, 'rb') as f:
                    files = {'media': (local_path.name, f, f'image/{local_path.suffix.lstrip(".")}')}
                    response = requests.post(upload_url, files=files, timeout=60)
                    data = response.json()
                    if 'url' in data:
                        return data['url']

            raise Exception(f"上传图片失败: [{errcode}] {errmsg}")

        return data['url']

    def upload_cover_image(self, file_path: str) -> str:
        """上传封面图（永久素材）

        注意：微信要求封面必须是永久素材，临时素材 media_id 会过期

        Args:
            file_path: 本地图片文件路径

        Returns:
            永久素材的 media_id
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"封面图片不存在: {file_path}")

        token = get_access_token()
        upload_url = f"{self.UPLOAD_FOREVER_MEDIA_URL}?access_token={token}&type=image"

        with open(path, 'rb') as f:
            files = {'media': (path.name, f, f'image/{path.suffix.lstrip(".")}')}
            response = requests.post(upload_url, files=files, timeout=60)

        data = response.json()

        if 'media_id' not in data:
            errcode = data.get('errcode')
            errmsg = data.get('errmsg', 'Unknown error')

            # Token 过期，刷新重试
            if errcode == 40001:
                token = get_access_token(force_refresh=True)
                upload_url = f"{self.UPLOAD_FOREVER_MEDIA_URL}?access_token={token}&type=image"
                with open(path, 'rb') as f:
                    files = {'media': (path.name, f, f'image/{path.suffix.lstrip(".")}')}
                    response = requests.post(upload_url, files=files, timeout=60)
                    data = response.json()
                    if 'media_id' in data:
                        return data['media_id']

            raise Exception(f"上传封面失败: [{errcode}] {errmsg}")

        return data['media_id']

    def batch_process_content_images(self, html_content: str,
                                     progress_callback=None) -> Tuple[str, List[Dict]]:
        """批量处理正文中的图片

        Args:
            html_content: 原始 HTML 内容
            progress_callback: 进度回调函数 (current, total, url)

        Returns:
            (替换后的 HTML, 替换记录列表)
        """
        # 查找所有 <img> 标签
        img_pattern = re.compile(r'<img[^>]+src=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)

        matches = list(img_pattern.finditer(html_content))
        total = len(matches)

        replacements = []
        result_html = html_content

        for idx, match in enumerate(matches, 1):
            original_tag = match.group(0)
            original_url = match.group(1)

            # 跳过已经是微信域名的图片
            if 'mmbiz.qpic.cn' in original_url or 'mmbizurl.cn' in original_url:
                continue

            try:
                if progress_callback:
                    progress_callback(idx, total, original_url)

                # 上传图片
                wechat_url = self.upload_content_image_from_url(original_url)

                # 替换 URL
                new_tag = original_tag.replace(original_url, wechat_url)
                result_html = result_html.replace(original_tag, new_tag)

                replacements.append({
                    'original_url': original_url,
                    'wechat_url': wechat_url,
                    'status': 'success'
                })

                # 避免请求过快
                time.sleep(0.5)

            except Exception as e:
                replacements.append({
                    'original_url': original_url,
                    'error': str(e),
                    'status': 'failed'
                })

        return result_html, replacements


def get_material_manager() -> MaterialManager:
    """获取 MaterialManager 实例"""
    return MaterialManager()


if __name__ == "__main__":
    # 测试代码
    manager = get_material_manager()

    # 测试防盗链转存
    test_url = "https://example.com/image.jpg"
    try:
        result = manager.upload_content_image_from_url(test_url)
        print(f"上传成功: {result}")
    except Exception as e:
        print(f"上传失败: {e}")
