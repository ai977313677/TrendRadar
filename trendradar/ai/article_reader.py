# coding=utf-8
"""
内置文章正文抓取器（定制 G5，替代 mcp_server 依赖）

只做一件事：给定 URL 返回正文。优先使用 trafilatura（专业正文抽取库），
不可用时直接返回失败——不做手写 HTML 解析兜底，因为抽取质量差的正文
会让下游摘要模型误判，宁缺毋滥。
"""

from typing import Any, Dict


class BuiltinArticleReader:
    """基于 trafilatura 的正文抓取器（接口与 mcp_server.tools.article_reader.ArticleReader 兼容）"""

    def read_article(
        self, url: str, timeout: int = 30, provider: str = "auto"
    ) -> Dict[str, Any]:
        """
        抓取并抽取正文

        Returns:
            {"success": True, "data": {"title": str, "content": str}}
            或 {"success": False, "error": {"message": str}}
        """
        try:
            import trafilatura
        except Exception as e:
            return {"success": False, "error": {"message": f"trafilatura 未安装: {e}"}}

        try:
            downloaded = trafilatura.fetch_url(url)
            if not downloaded:
                return {"success": False, "error": {"message": "下载失败或页面为空"}}

            text = trafilatura.extract(
                downloaded,
                include_comments=False,
                include_tables=False,
                favor_recall=False,
            )
            if not text:
                return {"success": False, "error": {"message": "正文抽取为空"}}

            title = ""
            try:
                meta = trafilatura.extract_metadata(downloaded)
                if meta is not None:
                    title = (meta.title or "").strip()
            except Exception:
                pass

            return {"success": True, "data": {"title": title, "content": text}}
        except Exception as e:
            return {"success": False, "error": {"message": f"{type(e).__name__}: {e}"}}
