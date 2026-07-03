#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
测试脚本：验证参考图匹配优化效果
"""

import sys
import os

# 添加项目路径到Python路径
workspace_path = os.getenv("COZE_WORKSPACE_PATH", "/workspace/projects")
sys.path.insert(0, workspace_path)
sys.path.insert(0, os.path.join(workspace_path, "src"))

from graphs.graph import main_graph

def test_reference_matching():
    """测试参考图匹配功能"""
    print("=" * 80)
    print("开始测试参考图匹配优化效果")
    print("=" * 80)
    print()

    # 测试用例：有机稻米生产视频
    test_input = {
        "user_request": "制作一个关于有机稻米生产的宣传视频，展示从稻田到餐桌的全过程"
    }

    print(f"输入请求: {test_input['user_request']}")
    print()
    print("-" * 80)
    print("开始执行工作流...")
    print("-" * 80)
    print()

    try:
        result = main_graph.invoke(test_input)

        print()
        print("-" * 80)
        print("工作流执行完成！")
        print("-" * 80)
        print()
        print(f"最终视频URL: {result['final_video_url']}")
        print()
        print("质量评估报告:")
        print(f"  总体分数: {result['quality_report']['overall_score']}")
        print(f"  详细说明: {result['quality_report']['details']}")
        print(f"  是否通过: {'是' if result['quality_report']['is_passed'] else '否'}")
        print()
        print("素材库:")
        for asset_type, asset_list in result['asset_library'].items():
            print(f"  {asset_type}: {len(asset_list)} 个文件")
        print()

    except Exception as e:
        print()
        print("-" * 80)
        print("工作流执行失败！")
        print("-" * 80)
        print()
        print(f"错误信息: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    test_reference_matching()
