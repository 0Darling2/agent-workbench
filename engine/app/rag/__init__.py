# RAG 子包（阶段 2 / G2）。职责：上传→解析→切片→Dense+BM25+RRF→重排→隔离检索。
#教材仓库参照：app/agents/ 下检索链与 Milvus 分区隔离；本项目 dev 形态向量库裁决为 Chroma 嵌入式
# （用户裁决 m00993），部署形态换 Milvus（阶段 7），与 checkpoint 形态裁决同构。