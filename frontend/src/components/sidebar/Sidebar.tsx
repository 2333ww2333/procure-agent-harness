"use client";

import { BookOpen, PanelLeftOpen, PanelLeftClose } from "lucide-react";
import { Conversation } from "@/lib/types";
import Logo from "./Logo";
import NewChatButton from "./NewChatButton";
import SearchBox from "./SearchBox";
import HistoryList from "./HistoryList";

interface Props {
  conversations: Conversation[];
  activeThreadId: string;
  searchQuery: string;
  onSearchChange: (v: string) => void;
  onNewChat: () => void;
  onOpenKnowledge: () => void;
  onSelectThread: (id: string) => void;
  onDeleteThread: (id: string) => void;
  collapsed: boolean;
  onToggle: () => void;
}

/**
 * 左侧栏：展开/收起在同一个 aside 上做宽度过渡，
 * 收起态显示窄条（与右侧面板折叠逻辑对称）。
 */
export default function Sidebar({
  conversations,
  activeThreadId,
  searchQuery,
  onSearchChange,
  onNewChat,
  onOpenKnowledge,
  onSelectThread,
  onDeleteThread,
  collapsed,
  onToggle,
}: Props) {
  return (
    <aside
      className={`h-screen flex flex-col bg-[#F9FAFB] border-r border-gray-200 shrink-0 overflow-hidden transition-[width] duration-300 ease-in-out ${
        collapsed ? "w-9" : "w-[280px]"
      }`}
    >
      {collapsed ? (
        <button
          onClick={onToggle}
          title="展开侧边栏"
          className="w-9 flex flex-col items-center py-3 gap-3 text-gray-400 hover:text-blue-600 transition-colors"
        >
          <PanelLeftOpen size={16} />
          <span className="text-[10px] [writing-mode:vertical-rl] tracking-widest">
            会话历史
          </span>
        </button>
      ) : (
        <div className="relative w-[280px] h-full flex flex-col shrink-0 animate-fade-in">
          {/* 收起按钮固定在顶部右侧，与折叠窄条的展开按钮位置一致 */}
          <button
            onClick={onToggle}
            title="收起侧边栏"
            className="absolute top-4 right-3 z-10 p-1.5 rounded-md text-gray-400 hover:text-gray-600 hover:bg-gray-100 transition-colors"
          >
            <PanelLeftClose size={16} />
          </button>
          <Logo />
          <NewChatButton onClick={onNewChat} />
          <div className="px-3 pb-2">
            <button
              onClick={onOpenKnowledge}
              className="w-full flex items-center gap-2 px-3 py-2 text-xs font-medium text-blue-700 bg-blue-50/80 hover:bg-blue-100/80 border border-blue-200/70 rounded-lg transition-colors"
            >
              <BookOpen size={14} />
              <span>企业知识库（RAG）</span>
            </button>
          </div>
          <SearchBox value={searchQuery} onChange={onSearchChange} />
          <HistoryList
            conversations={conversations}
            activeThreadId={activeThreadId}
            onSelect={onSelectThread}
            onDelete={onDeleteThread}
          />
          <div className="px-4 py-3 border-t border-gray-200">
            <span className="text-[11px] text-gray-400">DeepAgent v1.0.0</span>
          </div>
        </div>
      )}
    </aside>
  );
}
