# 大肥鱼 · 5 套科研换装与动作包

内置 image_gen 已参考原立绘生成全部五套 PNG。**当前素材为 1672×941 RGB 品红底概念图，背景存在色差，并非严格纯 #FF00FF，也没有 alpha。需要精修、抠像、统一构图后使用；本次未生成 WebM 或修改运行组件。** 具体缺陷见 [REVIEW.md](REVIEW.md)，完整英文生成提示词与动作规格见 [pet_costumes_pack.json](pet_costumes_pack.json)。

| PNG / id | 造型与动作 | 状态 / 上下文 | 当前 API clip → 建议新增 clip |
| --- | --- | --- | --- |
| glasses_reading.png | 青蓝金边圆框眼镜、厚精装文献、荧光笔；伴读翻页 | idle / literature | idle → glasses_reading |
| pcr_pipette.png | 蓝紫手套、头顶护目镜、移液枪、8 连排；严谨加样 | working / coder | working → pcr_pipette |
| clean_bench.png | 蓝帽、无菌袖套与手套、喷壶、玻璃挡板；轻晃闭管 | working / sop | working → clean_bench |
| running_gel_plate.png | 实验手套、淡琥珀 LB 锥形瓶；原地踏步送样 | working / running | working → running_gel_plate |
| inspect_petri.png | 手套、封闭荧光培养皿、记号笔；观察计数点头 | celebrate / review | celebrate → inspect_petri |

running_gel_plate 是约定 ID，选用“摇菌送样”分支，不额外添加电泳装置。动作是角色表演，不作为实验操作教学。

## 配置与动作

每套包含 id、label、emoji、badge、outfit_summary、props、3 条中文 speech_lines、英文 image_gen_prompt 与 i2v_prompt。action_loops 为 3600ms，提供分段动作、duration_ms、easing、transform_origin、iterations 和 CSS/WAAPI 兼容的 offset/transform 关键帧，首尾变换一致。

扁平 PNG 只能对 sprite 轨道施加整图运动。book_page、pipette_hand、sample_hand、tail、head 需要独立分层、遮挡补画和绑定，不能把手部轨道施加到整张图。WebM 烘焙动作后应停用重复的 CSS 摇摆。reduced-motion 应展示抠像静帧。

## BioPetOverlay.tsx 接入说明（尚未实施）

web/src/components/BioPetOverlay.tsx 当前 PetState 只有 idle / working，celebrate 是 DisplayState 临时覆盖。组件固定切换原立绘、眨眼图和笑脸图，useLive2d=false、resolvedClip="idle"，没有视频渲染分支。

后续增加独立 costumeId / context，以 display_state AND context 匹配 workbench_state_trigger；celebrate 优先，结束后回到此前工作状态，缺失上下文保持基础造型。literature/coder/sop/running/review 不应直接当作 PetState。coder 目前也是 SOP 导航目标，需由上层明确区分 coder 与 sop，避免冲突。现有 bio-pet-event 不解析换装字段，须扩展后才会生效。

图片路线应加载 /pet/costumes/<id>.png 对应的**完成抠像版本**，不能直接显示当前品红底文件；每套需有自身表情帧，避免眨眼时闪回原版无道具造型。视频路线校验 available_clips，使用 autoPlay / loop / muted / playsInline、静帧 poster、失败回退；新片首帧可绘制后再替换旧片，避免空白闪烁。保留拖动、缩放和键盘互动。

## /api/pet/webm/{clip} 现状

server/app/main.py 的固定白名单：

| clip | 本地 dsh-pet 文件名 |
| --- | --- |
| idle | 待机呼吸休闲.webm |
| working | 写代码.webm |
| thinking | 工作状态-思考冒泡.webm |
| celebrate | 点击回应-开心跃动.webm |
| wave | 点击回应-元气挥手.webm |
| bubble | 鲸鱼吐泡泡特效.webm |

接口需要登录，依次查找服务端用户目录的 .dsh/profiles/desktop/node_modules/dsh-pet/assets/webm 和 .dsh/node_modules/dsh-pet/assets/webm。本机第一目录存在。它不会扫描 web/public/pet/costumes/。

/api/pet/webm/glasses_reading 等建议 URL **当前未注册，会 404**。后续需扩展固定白名单及资源查找位置，并让 /api/pet/status 返回新 clips；推荐应用自管的持久资源目录，避免包更新覆盖。也可选择 /pet/costumes/<id>.webm 静态路线，但不要误以为复制到 public 就会被 API 发现。本任务未部署 dsh-pet 文件、改动接口或推送 GitHub。

## 从本包制作透明循环视频

1. 锁定参考图的人脸和配色，精修当前素材。使用受保护主体蒙版把外部背景归一为 RGB(255,0,255)，再去品红溢色、抠柔和 alpha。检查呆毛空洞、发丝缝、玻璃、尾部和鞋沿；保护白大褂与青色菌落。
2. 按主体包围盒统一构图：640×360，活动安全区 x=110..530、y=16..336，脚底 y=332。等比缩放，给手脚动作留余量。不能把当前宽画布直接拉伸；整画布等比缩放也会让主体高度超出安全区。
3. 每套 i2v_prompt 供后续 Kling/Hailuo/ComfyUI 使用，本任务未调用这些视频服务。若只能生成 RGB MP4，应导出无损帧再时序抠像，改文件后缀不能获得透明。3.6 秒 / 30fps = 108 帧，概念末姿态与首姿态一致，编码不追加重复终帧。
4. 已有连续编号、640×360 RGBA PNG 帧后，参考以下命令编码；本任务尚未运行此制作流程：

```powershell
ffmpeg -framerate 30 -start_number 0 -i frames/%04d.png -frames:v 108 -an -c:v libvpx-vp9 -pix_fmt yuva420p -b:v 0 -crf 20 -auto-alt-ref 0 glasses_reading.webm
ffprobe -v error -show_entries stream=codec_name,width,height,pix_fmt,r_frame_rate:stream_tags=alpha_mode:format=duration -of json glasses_reading.webm
ffmpeg -c:v libvpx-vp9 -i glasses_reading.webm -vf alphaextract -frames:v 1 alpha-check.png
```

其他套装替换输出名。本机 dsh-pet 样片实测为 24fps / 约 10.042 秒；本包按需求指定 3.6 秒 / 30fps，格式兼容不要求相同片长或帧率。

ffprobe 可能显示 yuv420p 同时带 ALPHA_MODE=1，需用 libvpx-vp9 解码验证真实 alpha，再在黑、白、棋盘背景播放检查。验收 640×360、3–4 秒、无音轨、透明区域 alpha=0、主体实心区接近 255、无品红边，连续循环 10 次无姿态跳变、菌落数量变化或液面突变。视频生产和浏览器运行验收仍待执行。

