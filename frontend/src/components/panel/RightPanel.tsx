"use client";

import { ListChecks, GitBranch, SearchCheck, PanelRightClose, PanelRightOpen } from "lucide-react";
import { TodoItem, HarnessTraceEntry, ReviewResultView } from "@/lib/types";

interface Props {
  todos: TodoItem[];
  todoVisible: boolean;
  trace: HarnessTraceEntry[];
  review: ReviewResultView | null;
  streaming: boolean;
  collapsed: boolean;
  onToggle: () => void;
}

const VERDICT_STYLE: Record<string, { text: string; cls: string }> = {
  satisfied: { text: "审查通过", cls: "bg-green-50 text-green-700 border-green-200" },
  needs_revision: { text: "未通过，已打回修订", cls: "bg-amber-50 text-amber-700 border-amber-200" },
  failed: { text: "审查失败", cls: "bg-red-50 text-red-700 border-red-200" },
};

function fmtTime(ts?: string): string {
  if (!ts) return "";
  try {
    return new Date(ts).toLocaleTimeString("zh-CN", { hour12: false });
  } catch {
    return "";
  }
}

function TodoStatusIcon({ status }: { status: TodoItem["status"] }) {
  if (status === "complete")
    return <span className="text-green-600 text-xs shrink-0">✓</span>;
  if (status === "in_progress")
    return <span className="text-blue-600 text-xs shrink-0 animate-pulse">●</span>;
  if (status === "cancelled")
    return <span className="text-gray-400 text-xs shrink-0 line-through">－</span>;
  return <span className="text-gray-300 text-xs shrink-0">○</span>;
}

/**
 * 右侧面板：Harness 工作流详情
 * - 任务计划：todo 清单实时状态
 * - 阶段流转：思考→规划→执行→审查→完成 时间线（含历史会话持久化 trace）
 * - 审查结果：评审器结构化判定（verdict / explanation / criteria）
 */
export default function RightPanel({
  todos,
  todoVisible,
  trace,
  review,
  streaming,
  collapsed,
  onToggle,
}: Props) {
  const isEmpty = !todoVisible && trace.length === 0 && !review;

  return (
    <aside
      className={`h-screen flex flex-col bg-[#F9FAFB] border-l border-gray-200 shrink-0 overflow-hidden transition-[width] duration-300 ease-in-out ${
        collapsed ? "w-9" : "w-[300px]"
      }`}
    >
      {collapsed ? (
        <button
          onClick={onToggle}
          title="展开工作流详情"
          className="w-9 flex flex-col items-center py-3 gap-3 text-gray-400 hover:text-blue-600 transition-colors"
        >
          <PanelRightOpen size={16} />
          <span className="text-[10px] [writing-mode:vertical-rl] tracking-widest">
            工作流详情
          </span>
        </button>
      ) : (
        <div className="w-[300px] h-full flex flex-col shrink-0 animate-fade-in">
      {/* 面板头 */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-gray-200">
        <span className="text-sm font-medium text-gray-700">工作流详情</span>
        <button
          onClick={onToggle}
          title="收起右侧面板"
          className="p-1.5 rounded-md text-gray-400 hover:text-gray-600 hover:bg-gray-100 transition-colors"
        >
          <PanelRightClose size={16} />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {isEmpty && (
          <div className="text-xs text-gray-400 leading-relaxed px-1 pt-6 text-center">
            开始对话后，这里会实时展示
            <br />
            任务计划、阶段流转与审查结果
          </div>
        )}

        {/* 任务计划 */}
        {todoVisible && todos.length > 0 && (
          <section className="bg-white rounded-lg border border-gray-200 p-3">
            <div className="flex items-center gap-1.5 mb-2">
              <ListChecks size={14} className="text-blue-600" />
              <span className="text-xs font-medium text-gray-700">任务计划</span>
              <span className="text-[10px] text-gray-400 ml-auto">
                {todos.filter((t) => t.status === "complete").length}/{todos.length}
              </span>
            </div>
            <ul className="space-y-1.5">
              {todos.map((t) => (
                <li key={t.id} className="flex items-start gap-2 text-xs">
                  <TodoStatusIcon status={t.status} />
                  <span
                    className={
                      t.status === "complete"
                        ? "text-gray-400 line-through"
                        : t.status === "in_progress"
                          ? "text-gray-800"
                          : "text-gray-600"
                    }
                  >
                    {t.content}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* 阶段流转时间线 */}
        {trace.length > 0 && (
          <section className="bg-white rounded-lg border border-gray-200 p-3">
            <div className="flex items-center gap-1.5 mb-2">
              <GitBranch size={14} className="text-indigo-600" />
              <span className="text-xs font-medium text-gray-700">阶段流转</span>
              <span className="text-[10px] text-gray-400 ml-auto">{trace.length} 条</span>
            </div>
            <div className="space-y-0">
              {trace.map((entry, idx) => {
                const time = fmtTime(entry.timestamp);
                const isLast = idx === trace.length - 1;
                if (entry.type === "review") {
                  const style = VERDICT_STYLE[entry.verdict ?? ""] ?? {
                    text: entry.verdict || "审查",
                    cls: "bg-gray-50 text-gray-600 border-gray-200",
                  };
                  return (
                    <div key={idx} className="flex gap-2 pb-2">
                      <div className="flex flex-col items-center">
                        <span className="w-2 h-2 rounded-full bg-purple-400 mt-1.5 shrink-0" />
                        {!isLast && <span className="w-px flex-1 bg-gray-200" />}
                      </div>
                      <div className="flex-1 min-w-0 pb-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span
                            className={`text-[10px] px-1.5 py-0.5 rounded border ${style.cls}`}
                          >
                            {style.text}
                          </span>
                          {time && <span className="text-[10px] text-gray-400">{time}</span>}
                        </div>
                        {entry.explanation && (
                          <p className="text-[11px] text-gray-600 mt-1 leading-relaxed break-words">
                            {entry.explanation}
                          </p>
                        )}
                      </div>
                    </div>
                  );
                }
                // phase / review_decision 条目
                return (
                  <div key={idx} className="flex gap-2 pb-2">
                    <div className="flex flex-col items-center">
                      <span className={`w-2 h-2 rounded-full mt-1.5 shrink-0 ${entry.phase === "done" ? "bg-green-400" : "bg-blue-400"}`} />
                      {!isLast && <span className="w-px flex-1 bg-gray-200" />}
                    </div>
                    <div className="flex-1 min-w-0 pb-1">
                      <span className="text-[11px] text-gray-700">
                        {entry.label || entry.phase}
                      </span>
                      {time && <span className="text-[10px] text-gray-400 ml-2">{time}</span>}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* 审查结果（最新一次的结构化判定） */}
        {review && (
          <section className="bg-white rounded-lg border border-gray-200 p-3">
            <div className="flex items-center gap-1.5 mb-2">
              <SearchCheck size={14} className="text-purple-600" />
              <span className="text-xs font-medium text-gray-700">审查结果</span>
              {typeof review.iteration === "number" && review.iteration > 0 && (
                <span className="text-[10px] text-gray-400 ml-auto">第 {review.iteration} 轮</span>
              )}
            </div>
            <span
              className={`inline-block text-[10px] px-1.5 py-0.5 rounded border mb-2 ${
                (VERDICT_STYLE[review.verdict] ?? { cls: "bg-gray-50 text-gray-600 border-gray-200" }).cls
              }`}
            >
              {(VERDICT_STYLE[review.verdict] ?? { text: review.verdict }).text}
            </span>
            {review.explanation && (
              <p className="text-[11px] text-gray-600 leading-relaxed mb-2 break-words">
                {review.explanation}
              </p>
            )}
            {review.criteria.length > 0 && (
              <ul className="space-y-1.5">
                {review.criteria.map((c, idx) => (
                  <li key={idx} className="text-[11px] leading-relaxed">
                    <div className="flex items-start gap-1.5">
                      <span className={`shrink-0 ${c.passed ? "text-green-600" : "text-red-500"}`}>
                        {c.passed ? "✓" : "✗"}
                      </span>
                      <span className="text-gray-700 break-words">{c.name}</span>
                    </div>
                    {!c.passed && c.gap && (
                      <p className="text-gray-400 ml-4 mt-0.5 break-words">{c.gap}</p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {streaming && (
          <div className="text-[10px] text-gray-400 text-center animate-pulse">实时更新中…</div>
        )}
      </div>
        </div>
      )}
    </aside>
  );
}
