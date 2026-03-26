"""
WeChat MP Callback Server
接收微信服务器推送的消息和事件

用途：
1. 接收用户消息（为后续 AI 客服做准备）
2. 接收关注/取消关注事件
3. 接收模板消息送达通知

注意：需要配置服务器 URL 到微信公众平台
"""
import hashlib
import time
import xml.etree.ElementTree as ET
from typing import Dict, Callable, Optional
from dataclasses import dataclass
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading


@dataclass
class WechatMessage:
    """微信消息数据结构"""
    to_user: str
    from_user: str
    create_time: int
    msg_type: str
    content: str = ""
    msg_id: str = ""
    event: str = ""
    event_key: str = ""
    raw_data: str = ""


class MessageHandler:
    """消息处理器基类"""

    def on_text_message(self, msg: WechatMessage) -> Optional[str]:
        """处理文本消息，返回回复内容"""
        return None

    def on_subscribe(self, msg: WechatMessage) -> Optional[str]:
        """处理关注事件"""
        return "感谢关注！我是您的 AI 助手，有什么可以帮您？"

    def on_unsubscribe(self, msg: WechatMessage) -> None:
        """处理取消关注事件"""
        pass

    def on_event(self, msg: WechatMessage) -> Optional[str]:
        """处理其他事件"""
        return None


class WechatCallbackHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器"""

    token: str = ""  # 需在启动时设置
    message_handler: Optional[MessageHandler] = None
    app_id: str = ""
    app_secret: str = ""

    def log_message(self, format, *args):
        """自定义日志格式"""
        print(f"[CallbackServer] {self.address_string()} - {format % args}")

    def do_GET(self):
        """处理微信服务器验证请求"""
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        signature = params.get('signature', [''])[0]
        timestamp = params.get('timestamp', [''])[0]
        nonce = params.get('nonce', [''])[0]
        echostr = params.get('echostr', [''])[0]

        if self._verify_signature(signature, timestamp, nonce):
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(echostr.encode())
        else:
            self.send_response(403)
            self.end_headers()

    def do_POST(self):
        """处理微信消息推送"""
        content_length = int(self.headers.get('Content-Length', 0))
        post_data = self.rfile.read(content_length).decode('utf-8')

        # 解析 XML
        try:
            msg = self._parse_xml(post_data)
            response = self._handle_message(msg)

            if response:
                self.send_response(200)
                self.send_header('Content-Type', 'application/xml; charset=utf-8')
                self.end_headers()
                xml_response = self._build_response(msg.from_user, msg.to_user, response)
                self.wfile.write(xml_response.encode('utf-8'))
            else:
                self.send_response(200)
                self.end_headers()

        except Exception as e:
            print(f"[CallbackServer] 处理消息失败: {e}")
            self.send_response(200)  # 微信要求必须返回 200
            self.end_headers()

    def _verify_signature(self, signature: str, timestamp: str, nonce: str) -> bool:
        """验证微信服务器签名"""
        if not all([self.token, timestamp, nonce]):
            return False

        tmp_list = [self.token, timestamp, nonce]
        tmp_list.sort()
        tmp_str = ''.join(tmp_list)
        hashcode = hashlib.sha1(tmp_str.encode()).hexdigest()

        return hashcode == signature

    def _parse_xml(self, xml_data: str) -> WechatMessage:
        """解析微信 XML 消息"""
        root = ET.fromstring(xml_data)

        def get_text(tag: str) -> str:
            elem = root.find(tag)
            return elem.text if elem is not None else ""

        return WechatMessage(
            to_user=get_text('ToUserName'),
            from_user=get_text('FromUserName'),
            create_time=int(get_text('CreateTime') or 0),
            msg_type=get_text('MsgType'),
            content=get_text('Content'),
            msg_id=get_text('MsgId'),
            event=get_text('Event'),
            event_key=get_text('EventKey'),
            raw_data=xml_data
        )

    def _handle_message(self, msg: WechatMessage) -> Optional[str]:
        """分发消息处理"""
        if not self.message_handler:
            return None

        handler = self.message_handler

        # 事件消息
        if msg.msg_type == 'event':
            if msg.event == 'subscribe':
                return handler.on_subscribe(msg)
            elif msg.event == 'unsubscribe':
                handler.on_unsubscribe(msg)
                return None
            else:
                return handler.on_event(msg)

        # 文本消息
        if msg.msg_type == 'text':
            return handler.on_text_message(msg)

        return None

    def _build_response(self, to_user: str, from_user: str, content: str) -> str:
        """构建 XML 回复"""
        timestamp = int(time.time())
        return f"""<xml>
<ToUserName><![CDATA[{to_user}]]></ToUserName>
<FromUserName><![CDATA[{from_user}]]></FromUserName>
<CreateTime>{timestamp}</CreateTime>
<MsgType><![CDATA[text]]></MsgType>
<Content><![CDATA[{content}]]></Content>
</xml>"""


class CallbackServer:
    """微信回调服务器

    使用示例：
        server = CallbackServer(token="your_token", port=8080)
        server.start()
    """

    def __init__(self, token: str, port: int = 8080,
                 message_handler: Optional[MessageHandler] = None):
        self.token = token
        self.port = port
        self.message_handler = message_handler or MessageHandler()
        self.server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self, blocking: bool = False):
        """启动服务器"""
        WechatCallbackHandler.token = self.token
        WechatCallbackHandler.message_handler = self.message_handler

        self.server = HTTPServer(('0.0.0.0', self.port), WechatCallbackHandler)
        print(f"[CallbackServer] 启动于 http://0.0.0.0:{self.port}")

        if blocking:
            self.server.serve_forever()
        else:
            self._thread = threading.Thread(target=self.server.serve_forever)
            self._thread.daemon = True
            self._thread.start()

    def stop(self):
        """停止服务器"""
        if self.server:
            self.server.shutdown()
            print("[CallbackServer] 已停止")


# 默认消息处理器（可继承自定义）
class DefaultMessageHandler(MessageHandler):
    """默认消息处理器 - 简单回复"""

    def on_text_message(self, msg: WechatMessage) -> Optional[str]:
        return f"收到您的消息: {msg.content}\n\n（AI 客服功能开发中...）"


def start_callback_server(token: str, port: int = 8080):
    """便捷启动函数"""
    handler = DefaultMessageHandler()
    server = CallbackServer(token=token, port=port, message_handler=handler)
    server.start(blocking=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="微信回调服务器")
    parser.add_argument("--token", required=True, help="微信 Token")
    parser.add_argument("--port", type=int, default=8080, help="监听端口")

    args = parser.parse_args()

    start_callback_server(args.token, args.port)
