import re
import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.assistant import app_context as assistant_context
from app.config import settings
from app.llm.llm_client import llm_client
from app.models.conversation import Conversation, ConversationContext, Message, RetrievedMemory
from app.models.memory import Memory
from app.personal_graph import store as personal_graph
from app.personal_graph.query import GRAPH_SLOTS
from app.prompts.memory_prompt import memory_prompt_builder
from app.semantic_search.search_engine import semantic_search_engine
from app.trace.recorder import trace, trace_error


class RAGPipeline:
    def get_or_create_conversation(self, db: Session, user_id: int, conversation_id: int | None, mode: str):
        if conversation_id:
            existing = db.query(Conversation).filter(Conversation.id == conversation_id, Conversation.user_id == user_id).first()
            if existing:
                existing.mode = mode or existing.mode
                db.commit()
                return existing

        conversation = Conversation(user_id=user_id, title="Memory Chat", mode=mode or "summary")
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        return conversation

    def retrieve(self, db: Session, question: str, mode: str):
        limit = settings.rag_context_limit
        if mode == "detailed":
            limit = min(12, limit + 4)
        results = semantic_search_engine.hybrid_search(db, question, limit=limit)
        return [self._item(item["memory"], item["score"]) for item in results]

    def consult_graph(self, db: Session, user_id: int, question: str, run_id: str) -> dict | None:
        """Learn statements in the message, then ask the personal graph about it."""
        if not settings.pkg_enabled:
            return None
        # Voice appends instructions ("Reply in ...") that are not the user's words.
        question = re.split(r"\n\n(?=Voice command intent:|Reply in )", question)[0].strip()
        try:
            learned = personal_graph.learn(db, user_id, question) if settings.pkg_learn_from_chat else None
            graph = personal_graph.ask(db, user_id, question)
            graph["learned_memory_id"] = learned["memory_id"] if learned else None
            return graph
        except Exception as exc:      # the graph must never block an answer
            db.rollback()
            trace_error("rag", "retrieval", exc, run_id=run_id, source="personal-graph",
                        data={"query": question[:300]})
            return None

    def consult_app(self, db: Session, user_id: int, question: str, run_id: str) -> dict | None:
        """Read-only facts about the app's modules and database, for app questions only."""
        try:
            ctx = assistant_context.build(db, user_id, question)
        except Exception as exc:      # the assistant must never block an answer
            db.rollback()
            trace_error("rag", "retrieval", exc, run_id=run_id, source="app-assistant",
                        data={"query": question[:300]})
            return None
        if ctx:
            trace("rag", "app_context", "ok",
                  message=f"App context for “{question[:90]}”: {len(ctx['tables'])} table(s), {len(ctx['modules'])} module(s)",
                  run_id=run_id, source="app-assistant",
                  data={"tables": ctx["tables"], "modules": ctx["modules"][:12],
                        "counts": ctx["counts"]}, value=question[:300])
        return ctx

    def add_graph_sources(self, db: Session, graph: dict | None, context_items: list[dict]) -> list[dict]:
        """Put the sources behind the graph's facts ahead of the similarity hits."""
        # The message just sent is not evidence about itself.
        learned = (graph or {}).get("learned_memory_id")
        context_items = [item for item in context_items if item["memory_id"] != learned]
        ids = [source["memory_id"] for source in (graph or {}).get("sources", [])][:GRAPH_SLOTS]
        if not ids:
            return context_items
        found = {m.id: m for m in db.query(Memory).filter(Memory.id.in_(ids)).all()}
        leading = [self._item(found[i], 1.0) for i in ids if i in found]
        rest = [item for item in context_items if item["memory_id"] not in found]
        return (leading + rest)[: max(len(context_items), len(leading))]

    @staticmethod
    def _item(memory, score) -> dict:
        return {
            "memory_id": memory.id,
            "title": memory.title,
            "content": memory.content[:1100],
            "source_type": memory.source_type,
            "app_source": memory.app_source,
            "session_id": memory.session_id,
            "screenshot_id": memory.screenshot_id,
            "timestamp": memory.created_at,
            "score": score,
        }

    def history(self, db: Session, conversation_id: int):
        rows = (
            db.query(Message)
            .filter(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
            .limit(30)
            .all()
        )
        return [{"role": row.role, "content": row.content} for row in rows]

    async def answer_stream(self, db: Session, user_id: int, question: str, conversation_id: int | None, mode: str):
        conversation = self.get_or_create_conversation(db, user_id, conversation_id, mode)
        user_message = Message(conversation_id=conversation.id, role="user", content=question)
        db.add(user_message)
        db.commit()
        db.refresh(user_message)

        run_id = f"rag:{conversation.id}:{user_message.id}"
        retrieve_started = time.perf_counter()
        graph = self.consult_graph(db, user_id, question, run_id)
        context_items = self.add_graph_sources(db, graph, self.retrieve(db, question, conversation.mode))
        trace(
            "rag", "retrieval", "ok" if context_items else "skipped",
            message=(f"{len(context_items)} memory item(s) retrieved for “{question[:90]}”"
                     if context_items else f"No memories matched “{question[:90]}”"),
            run_id=run_id, source="rag-pipeline",
            duration_ms=(time.perf_counter() - retrieve_started) * 1000,
            data={"query": question[:300], "mode": conversation.mode,
                  "counts": len(context_items),
                  "graph": ({"outcome": graph["outcome"], "relations": graph["relations"],
                             "facts": len(graph["facts"])} if graph else None),
                  "context_used": [{"memory_id": item["memory_id"], "title": item["title"],
                                    "score": round(float(item["score"]), 4),
                                    "chars": len(item["content"])} for item in context_items[:8]]},
            value=question[:300],
        )
        for item in context_items:
            db.add(
                RetrievedMemory(
                    conversation_id=conversation.id,
                    message_id=user_message.id,
                    memory_id=item["memory_id"],
                    score=str(round(float(item["score"]), 4)),
                )
            )
        db.commit()

        history = self.history(db, conversation.id)
        app_ctx = self.consult_app(db, user_id, question, run_id)
        prompt = memory_prompt_builder.build(question, context_items, history, conversation.mode, graph=graph,
                                             app_context=app_ctx["text"] if app_ctx else None)

        full_response = ""
        yield {"type": "conversation", "conversation_id": conversation.id, "mode": conversation.mode}
        yield {"type": "references", "items": context_items}
        yield {"type": "typing", "status": "started"}
        # If no model is reachable, the graph can still answer what it knows.
        graph_answer = graph["text"] if graph and graph["facts"] else None
        if not graph_answer and app_ctx:
            graph_answer = app_ctx["fallback"]

        llm_started = time.perf_counter()
        try:
            async for token in llm_client.stream(prompt, context_items, fallback_answer=graph_answer):
                full_response += token
                yield {"type": "token", "token": token}
        except Exception as exc:
            trace_error("rag", "llm", exc, run_id=run_id, source="rag-pipeline",
                        data={"query": question[:300], "mode": conversation.mode})
            raise

        trace(
            "rag", "llm", "ok",
            message=f"{len(full_response)} answer chars from {getattr(llm_client, 'effective_model', None) or settings.openai_model}",
            run_id=run_id, source="rag-pipeline",
            duration_ms=(time.perf_counter() - llm_started) * 1000,
            data={"model": getattr(llm_client, "effective_model", None) or settings.openai_model,
                  "ollama": llm_client.is_ollama() if hasattr(llm_client, "is_ollama") else None,
                  "prompt_chars": sum(len(message.get("content") or "") for message in prompt),
                  "answer_chars": len(full_response),
                  "context_items": len(context_items)},
        )

        assistant_message = Message(conversation_id=conversation.id, role="assistant", content=full_response)
        db.add(assistant_message)
        conversation.updated_at = datetime.utcnow()
        if conversation.title == "Memory Chat":
            conversation.title = question[:80]
        self._update_context(db, conversation.id, question, full_response)
        db.commit()
        db.refresh(assistant_message)
        trace(
            "rag", "answer", "ok",
            message=f"Answer #{assistant_message.id} stored in conversation #{conversation.id}",
            run_id=run_id, source="rag-pipeline",
            data={"conversation_id": conversation.id, "message_id": assistant_message.id,
                  "question": question[:300], "mode": conversation.mode,
                  "references": [item["memory_id"] for item in context_items[:8]],
                  "chars": len(full_response)},
            value=full_response[:600],
        )
        yield {"type": "done", "message_id": assistant_message.id}

    def _update_context(self, db: Session, conversation_id: int, question: str, answer: str):
        context = db.query(ConversationContext).filter(ConversationContext.conversation_id == conversation_id).first()
        if not context:
            context = ConversationContext(conversation_id=conversation_id)
            db.add(context)
        context.last_user_reference = question[:1000]
        context.short_context = f"User asked: {question[:400]}\nAssistant answered: {answer[:700]}"


rag_pipeline = RAGPipeline()
