// 音轨锯 · Premiere Pro 宿主脚本入口
// 契约 D：全部函数 try/catch，错误也返回 JSON，绝不抛裸异常。
// 本文件必须保持 UTF-8 BOM；#include 路径相对本文件（panel/jsx/）。
// M2 读取桥在 read.jsx；M4 回插在 place.jsx；面板编排在 ../js/main.js（M5）。

#include "./read.jsx"
#include "./place.jsx"
