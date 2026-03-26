"""
WeChat MP Draft Manager
负责 HTML 内容清洗与草稿箱管理
"""
import json
import re
import time
import requests
from typing import Optional, Dict, Any, List
from dataclasses import dataclass

from token_manager import get_access_token


@dataclass
class DraftArticle:
    """草稿文章数据结构"""
    title: str
    content: str
    thumb_media_id: str
    author: str = ""
    digest: str = ""
    show_cover_pic: int = 0
    content_source_url: str = ""
    need_open_comment: int = 0
    only_fans_can_comment: int = 0


class HTMLSanitizer:
    """HTML 清洗器

    微信会静默删除违规排版导致内容消失！
    必须清洗以下元素：
    1. class、id 属性
    2. script 标签
    3. style 中的 position: fixed 或 float
    """

    # 危险样式属性（微信不支持）
    DANGEROUS_STYLES = [
        r'position\s*:\s*fixed',
        r'position\s*:\s*absolute',
        r'float\s*:\s*\w+',
        r'display\s*:\s*none',
        r'visibility\s*:\s*hidden',
        r'z-index\s*:',
        r'opacity\s*:\s*0',
    ]

    # 允许的标签白名单
    ALLOWED_TAGS = [
        'p', 'br', 'hr', 'div', 'span',
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
        'strong', 'b', 'em', 'i', 'u', 'strike', 'del',
        'a', 'img',
        'ul', 'ol', 'li',
        'blockquote', 'pre', 'code',
        'table', 'thead', 'tbody', 'tr', 'th', 'td'
    ]

    @classmethod
    def sanitize(cls, html: str) -> str:
        """清洗 HTML 内容

        Args:
            html: 原始 HTML

        Returns:
            清洗后的 HTML
        """
        if not html:
            return ""

        result = html

        # 1. 移除 script 标签及其内容
        result = re.sub(r'<script[^>]*>.*?</script>', '', result, flags=re.DOTALL | re.IGNORECASE)
        result = re.sub(r'<script[^>]*/?>', '', result, flags=re.IGNORECASE)

        # 2. 移除 style 标签
        result = re.sub(r'<style[^>]*>.*?</style>', '', result, flags=re.DOTALL | re.IGNORECASE)

        # 3. 移除 class 和 id 属性
        result = re.sub(r'\sclass=["\'][^"\']*["\']', '', result, flags=re.IGNORECASE)
        result = re.sub(r"\sclass=["\'][^"\']*["\']", '', result, flags=re.IGNORECASE)
        result = re.sub(r'\sid=["\'][^"\']*["\']', '', result, flags=re.IGNORECASE)
        result = re.sub(r"\sid=["\'][^"\']*["\']", '', result, flags=re.IGNORECASE)

        # 4. 清理危险样式
        for pattern in cls.DANGEROUS_STYLES:
            result = re.sub(
                rf'style=["\'][^"\']*{pattern}[^"\']*["\']',
                '',
                result,
                flags=re.IGNORECASE
            )

        # 5. 清理空 style 属性
        result = re.sub(r'\sstyle=["\']\s*["\']', '', result, flags=re.IGNORECASE)

        # 6. 移除事件处理属性
        result = re.sub(r'\son\w+=["\'][^"\']*["\']', '', result, flags=re.IGNORECASE)

        # 7. 清理 data- 属性
        result = re.sub(r'\sdata-[\w-]+=["\'][^"\']*["\']', '', result, flags=re.IGNORECASE)

        # 8. 确保 img 标签自闭合且没有危险属性
        result = re.sub(
            r'<img([^>]*?)>',
            lambda m: f'<img{cls._clean_img_attrs(m.group(1))}/>',
            result,
            flags=re.IGNORECASE
        )

        # 9. 清理评论
        result = re.sub(r'<!--.*?-->', '', result, flags=re.DOTALL)

        # 10. 清理多余空白
        result = re.sub(r'>\s+<', '><', result)
        result = re.sub(r'\s+', ' ', result)

        return result.strip()

    @classmethod
    def _clean_img_attrs(cls, attrs: str) -> str:
        """清理 img 标签属性"""
        # 只保留 src、alt、width、height、data-src
        allowed_attrs = ['src', 'alt', 'width', 'height', 'data-src']

        cleaned = []
        for attr in allowed_attrs:
            pattern = rf'{attr}=["\']([^"\']*)["\']'
            match = re.search(pattern, attrs, re.IGNORECASE)
            if match:
                cleaned.append(f'{attr}="{match.group(1)}"')

        return ' ' + ' '.join(cleaned) if cleaned else ''

    @classmethod
    def generate_digest(cls, html: str, max_length: int = 54) -> str:
        """从 HTML 生成摘要

        Args:
            html: HTML 内容
            max_length: 最大长度（微信限制 54 字符）

        Returns:
            纯文本摘要
        """
        # 移除所有标签
        text = re.sub(r'<[^>]+>', '', html)
        # 移除多余空白
        text = re.sub(r'\s+', ' ', text).strip()
        # 限制长度
        if len(text) > max_length:
            text = text[:max_length - 3] + '...'

        return text


class DraftManager:
    """微信草稿箱管理器"""

    ADD_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/add"
    GET_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/get"
    DELETE_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/delete"
    UPDATE_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/update"
    BATCH_GET_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/batchget"

    def __init__(self):
        self.sanitizer = HTMLSanitizer()

    def create_draft(self, article: DraftArticle, max_retries: int = 3) -> str:
        """创建草稿

        Args:
            article: 草稿文章数据
            max_retries: 最大重试次数

        Returns:
            草稿的 media_id
        """
        # 清洗内容
        clean_content = self.sanitizer.sanitize(article.content)

        # 构建请求体
        payload = {
            "articles": [{
                "title": article.title,
                "author": article.author,
                "digest": article.digest or self.sanitizer.generate_digest(article.content),
                "content": clean_content,
                "thumb_media_id": article.thumb_media_id,
                "show_cover_pic": article.show_cover_pic,
                "content_source_url": article.content_source_url,
                "need_open_comment": article.need_open_comment,
                "only_fans_can_comment": article.only_fans_can_comment
            }]
        }

        # 发送请求
        token = get_access_token()
        url = f"{self.ADD_DRAFT_URL}?access_token={token}"

        headers = {
            "Content-Type": "application/json; charset=utf-8"
        }

        # 关键：关闭 ASCII 转义，指定 UTF-8 编码
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')

        for attempt in range(max_retries):
            try:
                response = requests.post(url, data=data, headers=headers, timeout=60)
                result = response.json()

                if 'media_id' in result:
                    return result['media_id']

                errcode = result.get('errcode')
                errmsg = result.get('errmsg', 'Unknown error')

                # Token 过期，刷新重试
                if errcode == 40001 and attempt < max_retries - 1:
                    token = get_access_token(force_refresh=True)
                    url = f"{self.ADD_DRAFT_URL}?access_token={token}"
                    continue

                raise Exception(f"创建草稿失败: [{errcode}] {errmsg}")

            except requests.RequestException as e:
                if attempt < max_retries - 1:
                    time.sleep(1 * (attempt + 1))
                    continue
                raise Exception(f"请求失败: {e}")

        raise Exception("创建草稿失败：重试次数用尽")

    def get_draft(self, media_id: str) -> Dict[str, Any]:
        """获取草稿详情"""
        token = get_access_token()
        url = f"{self.GET_DRAFT_URL}?access_token={token}"

        payload = {"media_id": media_id}
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')

        response = requests.post(url, data=data, timeout=30)
        result = response.json()

        if 'news_item' in result:
            return result

        raise Exception(f"获取草稿失败: [{result.get('errcode')}] {result.get('errmsg')}")

    def delete_draft(self, media_id: str) -> bool:
        """删除草稿"""
        token = get_access_token()
        url = f"{self.DELETE_DRAFT_URL}?access_token={token}"

        payload = {"media_id": media_id}
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')

        response = requests.post(url, data=data, timeout=30)
        result = response.json()

        return result.get('errcode') == 0

    def list_drafts(self, offset: int = 0, count: int = 20,
                    no_content: int = 0) -> Dict[str, Any]:
        """批量获取草稿列表"""
        token = get_access_token()
        url = f"{self.BATCH_GET_DRAFT_URL}?access_token={token}"

        payload = {
            "offset": offset,
            "count": min(count, 20),  # 微信限制最大 20
            "no_content": no_content
        }
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')

        response = requests.post(url, data=data, timeout=30)
        result = response.json()

        if 'item' in result:
            return result

        raise Exception(f"获取草稿列表失败: [{result.get('errcode')}] {result.get('errmsg')}")


def get_draft_manager() -> DraftManager:
    """获取 DraftManager 实例"""
    return DraftManager()


if __name__ == "__main__":
    # 测试 HTML 清洗
    test_html = """
    <div class="article" id="main">
        <h1 style="position: fixed; top: 0;">测试标题</h1>
        <p>这是正文内容</p>
        <img src="http://example.com/img.jpg" class="lazy" data-src="http://example.com/img.jpg"/>
        <script>alert('xss')</script>
    </div>
    """

    sanitizer = HTMLSanitizer()
    cleaned = sanitizer.sanitize(test_html)
    print("清洗前:")
    print(test_html)
    print("\n清洗后:")
    print(cleaned)
