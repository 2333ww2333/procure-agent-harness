"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Sidebar from "@/components/sidebar/Sidebar";
import ChatArea from "@/components/chat/ChatArea";
import KnowledgeDrawer from "@/components/knowledge/KnowledgeDrawer";
import RightPanel from "@/components/panel/RightPanel";
import { useChat } from "@/hooks/useChat";
import { useHistory } from "@/hooks/useHistory";
import { getMessages, getHarnessTrace } from "@/lib/api";
import { ChatMessage, HarnessTraceEntry } from "@/lib/types";

export default function Home() {
  const chat = useChat();
  const history = useHistory();
  const wasStreaming = useRef(false);
  const [kbOpen, setKbOpen] = useState(false);
  // 两侧面板折叠状态（记忆到 localStorage，刷新后保持）
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  useEffect(() => {
    setLeftCollapsed(localStorage.getItem("panel.leftCollapsed") === "1");
    setRightCollapsed(localStorage.getItem("panel.rightCollapsed") === "1");
  }, []);
  const toggleLeft = (v: boolean) => {
    setLeftCollapsed(v);
    localStorage.setItem("panel.leftCollapsed", v ? "1" : "0");
  };
  const toggleRight = (v: boolean) => {
    setRightCollapsed(v);
    localStorage.setItem("panel.rightCollapsed", v ? "1" : "0");
  };

  // 聊天结束后自动刷新历史列表
  useEffect(() => {
    if (wasStreaming.current && !chat.streaming) {
      // 延迟 500ms 等待后端保存完成
      const timer = setTimeout(() => history.refresh(), 500);
      return () => clearTimeout(timer);
    }
    wasStreaming.current = chat.streaming;
  }, [chat.streaming, history]);

  const handleSelectThread = useCallback(
    async (threadId: string) => {
      try {
        const data = await getMessages(threadId);
        const msgs: ChatMessage[] = (data.messages || data || []).map(
          (m: Record<string, unknown>, idx: number) => ({
            id: (m.id as string) || `msg-${idx}`,
            role: (m.role as "user" | "assistant") || "assistant",
            content: (m.content as string) || "",
            source: m.source as string | undefined,
            toolCalls: m.toolCalls as ChatMessage["toolCalls"],
            timestamp: (m.timestamp as number) || Date.now(),
          })
        );
        // 同时加载持久化的 Harness 阶段流转 trace（历史可回看）
        let trace: HarnessTraceEntry[] = [];
        try {
          trace = await getHarnessTrace(threadId);
        } catch {
          trace = [];
        }
        chat.loadThread(threadId, msgs, trace);
      } catch {
        // 加载失败静默处理
      }
    },
    [chat]
  );

  const handleDeleteThread = useCallback(
    (threadId: string) => {
      history.remove(threadId);
      if (threadId === chat.threadId) {
        chat.newChat();
      }
    },
    [history, chat]
  );

  const handleSupplement = useCallback(
    (text: string) => {
      chat.resumeWith({ supplement: text });
    },
    [chat]
  );

  const handleResume = useCallback(
    (resume: Record<string, unknown>) => {
      chat.resumeWith(resume);
    },
    [chat]
  );

  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar
        conversations={history.conversations}
        activeThreadId={chat.threadId}
        searchQuery={history.searchQuery}
        onSearchChange={history.setSearchQuery}
        onNewChat={chat.newChat}
        onOpenKnowledge={() => setKbOpen(true)}
        onSelectThread={handleSelectThread}
        onDeleteThread={handleDeleteThread}
        collapsed={leftCollapsed}
        onToggle={() => toggleLeft(!leftCollapsed)}
      />
      <ChatArea
        messages={chat.messages}
        streaming={chat.streaming}
        thinking={chat.thinking}
        interrupted={chat.interrupted}
        interruptData={chat.interruptData}
        todoItems={chat.todoItems}
        todoVisible={chat.todoVisible}
        pendingQueue={chat.pendingQueue}
        phase={chat.phase}
        phaseLabel={chat.phaseLabel}
        hidePhaseIcons={!leftCollapsed && !rightCollapsed}
        onSend={chat.sendMessage}
        onSupplement={handleSupplement}
        onResume={handleResume}
      />
      <RightPanel
        todos={chat.todoItems}
        todoVisible={chat.todoVisible}
        trace={chat.harnessTrace}
        review={chat.lastReview}
        streaming={chat.streaming}
        collapsed={rightCollapsed}
        onToggle={() => toggleRight(!rightCollapsed)}
      />
      <KnowledgeDrawer open={kbOpen} onClose={() => setKbOpen(false)} />
    </div>
  );
}
