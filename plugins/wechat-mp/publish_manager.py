"""
WeChat MP Publish Manager
负责发布流程的串联与协调
"""
import json
import time
from typing import Optional, Dict, Any, Callable, List
from dataclasses import dataclass
from pathlib import Path

from token_manager import get_token_manager
from material_manager import get_material_manager
from draft_manager import get_draft_manager, DraftArticle, HTMLSanitizer


@dataclass
class PublishResult:
    """发布结果"""
    success: bool
    media_id: Optional[str] = None
    message: str = ""
    details: Dict[str, Any] = None

    def __post_init__(self):
        if self.details is None:
            self.details = {}


@dataclass
class PublishTask:
    """发布任务配置"""
    title: str
    content: str
    cover_image_path: str
    author: str = ""
    digest: str = ""
    content_source_url: str = ""
    show_cover_pic: bool = True
    need_open_comment: bool = True
    only_fans_can_comment: bool = False


class PublishManager:
    """微信发布管理器

    职责：
    1. 协调 Token、素材、草稿各模块
    2. 提供完整的发布流程封装
    3. 处理错误重试与日志记录
    """

    def __init__(self):
        self.token_manager = get_token_manager()
        self.material_manager = get_material_manager()
        self.draft_manager = get_draft_manager()
        self.sanitizer = HTMLSanitizer()

    def publish(self, task: PublishTask,
                progress_callback: Optional[Callable[[str, int, int], None]] = None) -> PublishResult:
        """执行完整的发布流程

        Args:
            task: 发布任务配置
            progress_callback: 进度回调 (stage, current, total)

        Returns:
            PublishResult
        """
        try:
            # Stage 1: 验证并上传封面
            if progress_callback:
                progress_callback("cover", 1, 4)

            self._log("开始上传封面图...")
            thumb_media_id = self.material_manager.upload_cover_image(task.cover_image_path)
            self._log(f"封面上传成功: {thumb_media_id[:20]}...")

            # Stage 2: 处理正文图片（防盗链转存）
            if progress_callback:
                progress_callback("images", 2, 4)

            self._log("开始处理正文图片...")
            processed_content, image_records = self._process_content_images(
                task.content,
                lambda cur, tot, url: self._log(f"  处理图片 {cur}/{tot}: {url[:50]}...")
            )

            success_count = sum(1 for r in image_records if r.get('status') == 'success')
            failed_count = len(image_records) - success_count
            self._log(f"图片处理完成: 成功 {success_count}, 失败 {failed_count}")

            # Stage 3: 清洗 HTML
            if progress_callback:
                progress_callback("sanitize", 3, 4)

            self._log("开始清洗 HTML...")
            clean_content = self.sanitizer.sanitize(processed_content)
            self._log("HTML 清洗完成")

            # Stage 4: 创建草稿
            if progress_callback:
                progress_callback("draft", 4, 4)

            self._log("开始创建草稿...")
            article = DraftArticle(
                title=task.title,
                content=clean_content,
                thumb_media_id=thumb_media_id,
                author=task.author,
                digest=task.digest,
                show_cover_pic=1 if task.show_cover_pic else 0,
                content_source_url=task.content_source_url,
                need_open_comment=1 if task.need_open_comment else 0,
                only_fans_can_comment=1 if task.only_fans_can_comment else 0
            )

            media_id = self.draft_manager.create_draft(article)
            self._log(f"草稿创建成功: {media_id[:30]}...")

            return PublishResult(
                success=True,
                media_id=media_id,
                message="发布成功",
                details={
                    "thumb_media_id": thumb_media_id,
                    "image_processed": len(image_records),
                    "image_success": success_count,
                    "image_failed": failed_count
                }
            )

        except Exception as e:
            self._log(f"发布失败: {e}", level="ERROR")
            return PublishResult(
                success=False,
                message=str(e),
                details={"error_type": type(e).__name__}
            )

    def _process_content_images(self, content: str,
                                 progress_callback: Optional[Callable] = None) -> tuple:
        """处理正文中的图片"""
        return self.material_manager.batch_process_content_images(
            content, progress_callback
        )

    def _log(self, message: str, level: str = "INFO") -> None:
        """记录日志"""
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] [{level}] {message}")

    def publish_from_file(self, article_json_path: str) -> PublishResult:
        """从 JSON 文件读取并发布

        JSON 格式：
        {
            "title": "文章标题",
            "content": "<html>正文</html>",
            "cover_image_path": "/path/to/cover.jpg",
            "author": "作者名",
            "digest": "摘要",
            ...
        }
        """
        path = Path(article_json_path)
        if not path.exists():
            return PublishResult(success=False, message=f"文件不存在: {article_json_path}")

        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            task = PublishTask(**data)
            return self.publish(task)

        except json.JSONDecodeError as e:
            return PublishResult(success=False, message=f"JSON 解析失败: {e}")
        except TypeError as e:
            return PublishResult(success=False, message=f"参数错误: {e}")

    def quick_publish(self, title: str, content: str,
                      cover_image_path: str, **kwargs) -> PublishResult:
        """快速发布接口"""
        task = PublishTask(
            title=title,
            content=content,
            cover_image_path=cover_image_path,
            **kwargs
        )
        return self.publish(task)


def get_publish_manager() -> PublishManager:
    """获取 PublishManager 实例"""
    return PublishManager()


# CLI 入口
def main():
    """命令行入口"""
    import argparse

    parser = argparse.ArgumentParser(description="微信发文工具")
    parser.add_argument("--file", "-f", help="文章 JSON 文件路径")
    parser.add_argument("--title", "-t", help="文章标题")
    parser.add_argument("--content", "-c", help="文章内容 HTML")
    parser.add_argument("--cover", help="封面图片路径")
    parser.add_argument("--author", "-a", default="", help="作者")
    parser.add_argument("--digest", "-d", default="", help="摘要")

    args = parser.parse_args()

    manager = get_publish_manager()

    if args.file:
        result = manager.publish_from_file(args.file)
    elif args.title and args.content and args.cover:
        result = manager.quick_publish(
            title=args.title,
            content=args.content,
            cover_image_path=args.cover,
            author=args.author,
            digest=args.digest
        )
    else:
        parser.print_help()
        return

    # 输出结果
    print("\n" + "="*50)
    if result.success:
        print(f"发布成功!")
        print(f"Media ID: {result.media_id}")
    else:
        print(f"发布失败: {result.message}")
    print("="*50)


if __name__ == "__main__":
    main()
