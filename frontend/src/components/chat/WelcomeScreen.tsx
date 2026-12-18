"use client";

import { CapabilityCard } from "@/lib/types";
import CapabilityCardComponent from "@/components/common/CapabilityCard";

const CARDS: CapabilityCard[] = [
  {
    icon: "chart",
    title: "供应商分析",
    description: "对供应商进行数据分析，生成可视化图表报告",
    prompt: "对所有供应商进行综合分析，生成对比图表",
  },
  {
    icon: "cart",
    title: "采购下单",
    description: "智能创建采购订单，支持数据补充和审批流程",
    prompt: "新增一个采购订单",
  },
  {
    icon: "package",
    title: "库存预警",
    description: "查看当前库存预警信息，及时发现低库存零部件",
    prompt: "查看当前库存预警信息",
  },
  {
    icon: "search",
    title: "零部件查询",
    description: "查询所有零部件的库存和价格信息",
    prompt: "查询所有零部件的库存和价格信息",
  },
];

interface Props {
  onPromptClick: (prompt: string) => void;
}

export default function WelcomeScreen({ onPromptClick }: Props) {
  return (
    <div className="flex-1 flex flex-col items-center justify-center px-8">
      <div className="max-w-2xl w-full text-center">
        {/* 标题 */}
        <h1 className="text-2xl font-bold text-gray-900 mb-2">
          基于 Harness Engineering 的智能助手
        </h1>
        <p className="text-sm text-gray-500 mb-8">
          集成供应商分析、订单管理、库存监控于一体
        </p>

        {/* 功能卡片 2x2 */}
        <div className="grid grid-cols-2 gap-4">
          {CARDS.map((card) => (
            <CapabilityCardComponent
              key={card.title}
              card={card}
              onClick={onPromptClick}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
