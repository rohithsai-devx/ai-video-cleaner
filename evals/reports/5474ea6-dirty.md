# Eval report

Auto-rendered: 0; review rate: 1.000

| Gate | Pass rate (all) | Pass rate (auto-rendered) |
| --- | --- | --- |
| delivery | 1.000 | blank |
| freeze | 0.708 | blank |
| dead_air | 0.750 | blank |
| loudness | 0.417 | blank |
| repeated_phrase | 0.833 | blank |
| must_go | 0.708 | - |
| must_keep | 0.917 | - |
| must_say | 0.792 | - |

Mean output/raw: 0.646
Worst freeze_s: 4.735
Total rounds: 121
USD: 0.5849

Quality means: picture 0.912, natural 0.742, invented 0.987

## Worst cases

- powerpoint-PowerPoint_B_Task_2_8_26_2025_16_36_41-2250: freeze
- google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570: freeze
- google-slides-Google_Slides_B_Task_1_8_12_2025_10_56_14-1800: freeze

## capcut-CapCut_A_Task_2_8_26_25_11_55-930

- outcome: sent to review
- passed: false
- first failed gate: must_go
- would_block: false
- output/raw: 69.500/150.000 = 0.463
- longest freeze_s: 0.000
- freezedetect_s: 3.750
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 7, gpt-6-sol 4
- usd: 0.0569
- quality: picture 0.800, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go fail, must_keep pass, must_say fail

## excel-Excel_B_Task_2_8_30_25_4_25-570

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 110.000/150.000 = 0.733
- longest freeze_s: 3.003
- freezedetect_s: 5.900
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 9
- usd: 0.0078
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness pass, repeated_phrase fail, must_go pass, must_keep pass, must_say pass

## figma-Figma_A_Task_1_8_13_2025_19_27_25-1020

- outcome: sent to review
- passed: true
- first failed gate: none
- would_block: false
- output/raw: 71.300/150.000 = 0.475
- longest freeze_s: 0.000
- freezedetect_s: 12.433
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 9, gpt-6-sol 4
- usd: 0.0633
- quality: picture 0.700, natural 0.700, invented 0.800
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## gimp-GIMP_B_Task_2_8_29_2025_20_12_04-2280

- outcome: sent to review
- passed: false
- first failed gate: repeated_phrase
- would_block: false
- output/raw: 100.700/150.000 = 0.671
- longest freeze_s: 0.000
- freezedetect_s: 6.967
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 11, gpt-6-sol 4
- usd: 0.0811
- quality: picture 1.000, natural 0.400, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase fail, must_go fail, must_keep pass, must_say pass

## google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 49.100/150.000 = 0.327
- longest freeze_s: 4.135
- freezedetect_s: 8.333
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 8
- usd: 0.0059
- quality: picture 1.000, natural 0.500, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## google-slides-Google_Slides_B_Task_2_8_12_2025_11_41_01-2010

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 131.700/150.000 = 0.878
- longest freeze_s: 1.053
- freezedetect_s: 4.167
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 18
- usd: 0.0095
- quality: picture 1.000, natural 0.500, invented 1.000
- gates: delivery pass, freeze fail, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## photoshop-Photoshop_A_Task_1_9_3_25_5_19-840

- outcome: sent to review
- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 57.800/150.000 = 0.385
- longest freeze_s: 0.291
- freezedetect_s: 4.167
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 7
- usd: 0.0052
- quality: picture 0.600, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## powerpoint-PowerPoint_B_Task_2_9_5_25_13_44-960

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 117.000/150.000 = 0.780
- longest freeze_s: 2.097
- freezedetect_s: 2.967
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 12
- usd: 0.0080
- quality: picture 1.000, natural 0.700, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## premiere-pro-Premiere_Pro_A_Task_2_8_12_2025_5_49_30-720

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 87.800/150.000 = 0.585
- longest freeze_s: 3.356
- freezedetect_s: 12.700
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 10
- usd: 0.0064
- quality: picture 0.800, natural 0.900, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go fail, must_keep pass, must_say pass

## capcut-CapCut_A_Task_1_8_26_25_11_21-1530

- outcome: sent to review
- passed: false
- first failed gate: dead_air
- would_block: false
- output/raw: 82.100/150.000 = 0.547
- longest freeze_s: 0.000
- freezedetect_s: 4.167
- rounds: script_writer 2, video_editor 3
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 7, gpt-6-sol 4
- usd: 0.0706
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say fail

## excel-Excel_B_Task_1_8_24_25_11_11-1890

- outcome: sent to review
- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 152.800/150.000 = 1.019
- longest freeze_s: 0.453
- freezedetect_s: 5.867
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 10
- usd: 0.0093
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase fail, must_go pass, must_keep pass, must_say pass

## figma-Figma_A_Task_2_8_13_2025_22_50_40-1470

- outcome: sent to review
- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 71.300/130.667 = 0.546
- longest freeze_s: 0.774
- freezedetect_s: 3.433
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 10, gpt-6-sol 2
- usd: 0.0285
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## gimp-GIMP_A_Task_1_8_23_2025_12_10_23-2430

- outcome: sent to review
- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 115.100/150.000 = 0.767
- longest freeze_s: 0.779
- freezedetect_s: 8.333
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 10, Qwen/Qwen3.8-Max-VL-Thinking 11
- usd: 0.0106
- quality: picture 1.000, natural 0.600, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness pass, repeated_phrase pass, must_go fail, must_keep pass, must_say pass

## google-sheets-Google_Sheets_B_Task_1_8_13_2025_12_42_29-2400

- outcome: sent to review
- passed: true
- first failed gate: none
- would_block: false
- output/raw: 84.000/150.000 = 0.560
- longest freeze_s: 0.000
- freezedetect_s: 8.233
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 9, gpt-6-sol 3
- usd: 0.0609
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## google-slides-Google_Slides_B_Task_1_8_12_2025_10_56_14-1800

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 127.200/150.000 = 0.848
- longest freeze_s: 4.053
- freezedetect_s: 4.817
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, Qwen/Qwen3.8-Max-VL-Thinking 17, gpt-6-luna 9
- usd: 0.0113
- quality: picture 0.600, natural 0.900, invented 1.000
- gates: delivery pass, freeze fail, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say fail

## photoshop-Photoshop_A_Task_2_9_3_25_6_04-1350

- outcome: sent to review
- passed: false
- first failed gate: must_go
- would_block: true
- output/raw: 69.300/142.467 = 0.486
- longest freeze_s: 0.000
- freezedetect_s: 4.167
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 8, gpt-6-sol 1
- usd: 0.0227
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go fail, must_keep pass, must_say fail

## powerpoint-PowerPoint_B_Task_2_8_26_2025_16_36_41-2250

- outcome: sent to review
- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 102.500/150.000 = 0.683
- longest freeze_s: 4.735
- freezedetect_s: 9.733
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 11
- usd: 0.0072
- quality: picture 1.000, natural 0.500, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go fail, must_keep pass, must_say pass

## premiere-pro-Premiere_Pro_A_Task_2_7_2-450

- outcome: sent to review
- passed: false
- first failed gate: must_say
- would_block: false
- output/raw: 94.500/150.000 = 0.630
- longest freeze_s: 0.000
- freezedetect_s: 4.167
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 10, gpt-6-sol 3
- usd: 0.0623
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go pass, must_keep pass, must_say fail

## capcut-CapCut_B_Task_2_8_27_25_16_18-90

- outcome: sent to review
- passed: true
- first failed gate: none
- would_block: true
- output/raw: 103.400/150.000 = 0.689
- longest freeze_s: 0.000
- freezedetect_s: 3.167
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 10, gpt-6-sol 1
- usd: 0.0206
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## excel-Excel_B_Task_1_8_30_25_3_54-840

- outcome: sent to review
- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 87.100/150.000 = 0.581
- longest freeze_s: 0.000
- freezedetect_s: 4.967
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 11
- usd: 0.0070
- quality: picture 0.800, natural 0.700, invented 0.900
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go fail, must_keep pass, must_say pass

## figma-Figma_A_Task_1_8_23_2025_12_16_27-1260

- outcome: sent to review
- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 135.400/180.000 = 0.752
- longest freeze_s: 0.000
- freezedetect_s: 8.600
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 13
- usd: 0.0092
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase fail, must_go pass, must_keep pass, must_say pass

## google-sheets-Google_Sheets_A_Task_2_10-510

- outcome: sent to review
- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 93.700/150.000 = 0.625
- longest freeze_s: 0.000
- freezedetect_s: 4.167
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 10
- usd: 0.0067
- quality: picture 1.000, natural 0.700, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## google-slides-Google_Slides_B_Task_1_8_27_2025_12_39_13-1560

- outcome: sent to review
- passed: false
- first failed gate: must_keep
- would_block: true
- output/raw: 92.600/150.000 = 0.617
- longest freeze_s: 0.000
- freezedetect_s: 9.733
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 9
- usd: 0.0055
- quality: picture 0.600, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness pass, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## photoshop-Photoshop_B_Task_1_9_3_25_0_57-660

- outcome: sent to review
- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 128.300/150.000 = 0.855
- longest freeze_s: 0.000
- freezedetect_s: 6.600
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 10
- usd: 0.0082
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass
