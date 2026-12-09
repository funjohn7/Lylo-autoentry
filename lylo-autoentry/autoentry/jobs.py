"""One browser task at a time. Pauses take effect between browser operations."""
import asyncio
from time import monotonic
from uuid import uuid4


class Stopped(Exception):
    pass


class Jobs:
    def __init__(self, browser, store):
        self.browser = browser
        self.store = store
        self.task = None
        self.gate = asyncio.Event()
        self.state = "idle"
        self.message = "请打开浏览器，在订单网站完成登录。"
        self.job = ""
        self.rows = []
        self.count = 0
        self.started = self.finished = 0
        self.connection = None
        self.config = None
        self.stopping = False

    def status(self):
        return dict(state=self.state, message=self.message, job=self.job,
                    rows=self.rows, count=self.count, logs=self.store.recent(),
                    seconds=round((self.finished or monotonic()) - self.started, 1) if self.started else 0)

    def start(self, config, opening):
        if self.task and not self.task.done():
            raise ValueError("已有任务运行中，请等待完成或先停止。")
        if not opening and self.connection != (config.url, config.channel):
            raise ValueError("请先用当前网址和浏览器打开订单页，完成手动登录。")
        self.job = uuid4().hex
        self.config = config
        self.rows = []
        self.count = 0
        self.started = monotonic()
        self.finished = 0
        self.gate.set()
        self.stopping = False
        self.state = "opening" if opening else "running"
        self.message = "正在打开专用浏览器" if opening else "正在读取当前订单列表"
        self.log(self.message)
        self.task = asyncio.create_task(self.run(config, opening))

    def log(self, message):
        self.store.log(f"[{self.job[:8]}] {message}")

    def control(self, action):
        if self.state not in ("running", "paused") or self.stopping:
            raise ValueError("当前任务无法执行此操作。")
        if action == "stop":
            self.stopping = True
            self.gate.set()
            self.message = "正在停止，等待当前浏览器操作结束。"
        elif action == "pause":
            self.gate.clear()
            self.state = "paused"
            self.message = "将在当前操作结束后暂停，点击继续可恢复。"
        elif action == "resume":
            self.state = "running"
            self.message = "继续采集"
            self.gate.set()
        else:
            raise ValueError("未知任务操作。")
        self.log(self.message)

    async def progress(self, message, count, needs_user=False):
        self.count = count
        if needs_user and not self.stopping:
            self.gate.clear()
            self.state = "paused"
            self.log(message)
        if not self.stopping and (needs_user or self.gate.is_set()):
            self.message = message
        await self.gate.wait()
        if self.stopping:
            raise Stopped()

    async def run(self, config, opening):
        try:
            if opening:
                self.connection = None
                await self.browser.open(config.url, config.channel)
                self.connection = (config.url, config.channel)
                self.state = "connected"
                self.message = "浏览器已打开。请手动登录并停在订单列表首页，再开始采集。"
            else:
                rows = await self.browser.extract(config.model_dump(), self.progress)
                await self.progress(self.message, len(rows))
                self.rows = rows
                self.state = "done"
                self.message = f"采集完成，共 {len(rows)} 条。请核对页数和原始数据。"
        except Stopped:
            self.state = "stopped"
            self.message = "已停止。回到列表起始页后可重新采集。"
        except ValueError as exc:
            self.state = "error"
            self.message = str(exc)
        except Exception:
            self.state = "error"
            self.message = "浏览器操作失败，请检查连接、登录状态和选择器，再打开浏览器重试。"
        finally:
            self.finished = monotonic()
            self.log(f"{self.message}（{self.finished - self.started:.1f} 秒）")

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.browser.close()
