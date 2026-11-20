# Eval report

| Gate | Pass rate |
| --- | --- |
| delivery | 0.750 |
| freeze | 0.875 |
| dead_air | 0.458 |
| loudness | 0.000 |
| repeated_phrase | 1.000 |
| must_go | 0.917 |
| must_keep | 0.333 |
| must_say | 0.625 |

Mean output/raw: 0.332
Worst freeze_s: 4.960
Total rounds: 106
USD: 0.4578

Quality means: picture 0.971, natural 0.841, invented 0.976

## Worst cases

- capcut-CapCut_B_Task_2_8_27_25_16_18-90: delivery
- excel-Excel_B_Task_2_8_30_25_4_25-570: delivery
- google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570: delivery

## capcut-CapCut_A_Task_2_8_26_25_11_55-930

- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 6.000/150.000 = 0.040
- longest freeze_s: 0.000
- freezedetect_s: 2.283
- rounds: script_writer 4, video_editor 0
- calls: gpt-6-luna 6
- usd: 0.0029
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## excel-Excel_B_Task_2_8_30_25_4_25-570

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 2, video_editor 3
- calls: unknown 1, gpt-6-luna 7, gpt-6-sol 5
- usd: 0.0299
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## figma-Figma_A_Task_1_8_13_2025_19_27_25-1020

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 21.967/150.000 = 0.146
- longest freeze_s: 0.000
- freezedetect_s: 5.000
- rounds: script_writer 1, video_editor 1
- calls: unknown 1, gpt-6-luna 5, Qwen/Qwen3.8-Max-VL-Thinking 2, gpt-6-sol 2
- usd: 0.0167
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## gimp-GIMP_B_Task_2_8_29_2025_20_12_04-2280

- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 28.967/150.000 = 0.193
- longest freeze_s: 0.000
- freezedetect_s: 3.633
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 3
- usd: 0.0050
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 2, video_editor 1
- calls: unknown 1, gpt-6-luna 5, gpt-6-sol 3
- usd: 0.0149
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## google-slides-Google_Slides_B_Task_2_8_12_2025_11_41_01-2010

- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 84.204/150.000 = 0.561
- longest freeze_s: 1.956
- freezedetect_s: 5.200
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 10, Qwen/Qwen3.8-Max-VL-Thinking 14
- usd: 0.0109
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## photoshop-Photoshop_A_Task_1_9_3_25_5_19-840

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 8, gpt-6-sol 4
- usd: 0.0263
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## powerpoint-PowerPoint_B_Task_2_9_5_25_13_44-960

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 15.800/150.000 = 0.105
- longest freeze_s: 0.000
- freezedetect_s: 1.700
- rounds: script_writer 2, video_editor 1
- calls: unknown 1, gpt-6-luna 5, Qwen/Qwen3.8-Max-VL-Thinking 2, gpt-6-sol 3
- usd: 0.0232
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## premiere-pro-Premiere_Pro_A_Task_2_8_12_2025_5_49_30-720

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 22.067/150.000 = 0.147
- longest freeze_s: 0.000
- freezedetect_s: 3.033
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 3, gpt-6-sol 4
- usd: 0.0477
- quality: picture 1.000, natural 0.500, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go fail, must_keep pass, must_say pass

## capcut-CapCut_A_Task_1_8_26_25_11_21-1530

- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 15.000/150.000 = 0.100
- longest freeze_s: 0.000
- freezedetect_s: 2.500
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 6
- usd: 0.0041
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## excel-Excel_B_Task_1_8_24_25_11_11-1890

- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 150.000/150.000 = 1.000
- longest freeze_s: 0.000
- freezedetect_s: 6.200
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 6
- usd: 0.0033
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## figma-Figma_A_Task_2_8_13_2025_22_50_40-1470

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 7.633/130.667 = 0.058
- longest freeze_s: 0.462
- freezedetect_s: 4.133
- rounds: script_writer 2, video_editor 2
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 2, gpt-6-sol 3
- usd: 0.0234
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## gimp-GIMP_A_Task_1_8_23_2025_12_10_23-2430

- passed: false
- first failed gate: dead_air
- would_block: false
- output/raw: 22.067/150.000 = 0.147
- longest freeze_s: 0.000
- freezedetect_s: 6.733
- rounds: script_writer 2, video_editor 1
- calls: unknown 1, gpt-6-luna 6, Qwen/Qwen3.8-Max-VL-Thinking 2, gpt-6-sol 2
- usd: 0.0175
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## google-sheets-Google_Sheets_B_Task_1_8_13_2025_12_42_29-2400

- passed: false
- first failed gate: dead_air
- would_block: false
- output/raw: 150.000/150.000 = 1.000
- longest freeze_s: 0.000
- freezedetect_s: 16.667
- rounds: script_writer 2, video_editor 3
- calls: unknown 1, gpt-6-luna 7, gpt-6-sol 4
- usd: 0.0249
- quality: picture blank, natural blank, invented blank
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## google-slides-Google_Slides_B_Task_1_8_12_2025_10_56_14-1800

- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 92.833/150.000 = 0.619
- longest freeze_s: 4.960
- freezedetect_s: 4.167
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 12
- usd: 0.0096
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze fail, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say fail

## photoshop-Photoshop_A_Task_2_9_3_25_6_04-1350

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 8.300/142.467 = 0.058
- longest freeze_s: 0.000
- freezedetect_s: 4.133
- rounds: script_writer 3, video_editor 1
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 1, gpt-6-sol 3
- usd: 0.0205
- quality: picture 1.000, natural 0.900, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## powerpoint-PowerPoint_B_Task_2_8_26_2025_16_36_41-2250

- passed: false
- first failed gate: loudness
- would_block: true
- output/raw: 17.500/150.000 = 0.117
- longest freeze_s: 0.000
- freezedetect_s: 7.167
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 2
- usd: 0.0046
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go fail, must_keep fail, must_say pass

## premiere-pro-Premiere_Pro_A_Task_2_7_2-450

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 8, gpt-6-sol 4
- usd: 0.0257
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## capcut-CapCut_B_Task_2_8_27_25_16_18-90

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 1, video_editor 3
- calls: unknown 1, gpt-6-luna 6, gpt-6-sol 4
- usd: 0.0255
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say fail

## excel-Excel_B_Task_1_8_30_25_3_54-840

- passed: false
- first failed gate: freeze
- would_block: true
- output/raw: 59.117/150.000 = 0.394
- longest freeze_s: 1.230
- freezedetect_s: 8.333
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 8, Qwen/Qwen3.8-Max-VL-Thinking 7
- usd: 0.0069
- quality: picture 1.000, natural 0.800, invented 1.000
- gates: delivery pass, freeze fail, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## figma-Figma_A_Task_1_8_23_2025_12_16_27-1260

- passed: false
- first failed gate: loudness
- would_block: false
- output/raw: 21.800/180.000 = 0.121
- longest freeze_s: 0.000
- freezedetect_s: 6.367
- rounds: script_writer 3, video_editor 3
- calls: unknown 1, gpt-6-luna 9, Qwen/Qwen3.8-Max-VL-Thinking 3, gpt-6-sol 4
- usd: 0.0474
- quality: picture 0.600, natural 0.700, invented 0.800
- gates: delivery pass, freeze pass, dead_air pass, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## google-sheets-Google_Sheets_A_Task_2_10-510

- passed: false
- first failed gate: dead_air
- would_block: false
- output/raw: 26.350/150.000 = 0.176
- longest freeze_s: 0.000
- freezedetect_s: 4.167
- rounds: script_writer 1, video_editor 3
- calls: unknown 1, gpt-6-luna 7, Qwen/Qwen3.8-Max-VL-Thinking 2, gpt-6-sol 4
- usd: 0.0377
- quality: picture 0.900, natural 0.800, invented 0.800
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass

## google-slides-Google_Slides_B_Task_1_8_27_2025_12_39_13-1560

- passed: false
- first failed gate: dead_air
- would_block: true
- output/raw: 150.000/150.000 = 1.000
- longest freeze_s: 0.000
- freezedetect_s: 9.733
- rounds: script_writer 4, video_editor 0
- calls: unknown 1, gpt-6-luna 6
- usd: 0.0033
- quality: picture 1.000, natural 1.000, invented 1.000
- gates: delivery pass, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep pass, must_say pass

## photoshop-Photoshop_B_Task_1_9_3_25_0_57-660

- passed: false
- first failed gate: delivery
- would_block: false
- output/raw: blank/150.000 = blank
- longest freeze_s: 0.000
- freezedetect_s: blank
- rounds: script_writer 2, video_editor 3
- calls: unknown 1, gpt-6-luna 7, gpt-6-sol 4
- usd: 0.0259
- quality: picture blank, natural blank, invented blank
- gates: delivery fail, freeze pass, dead_air fail, loudness fail, repeated_phrase pass, must_go pass, must_keep fail, must_say pass
