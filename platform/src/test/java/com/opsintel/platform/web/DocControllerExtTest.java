package com.opsintel.platform.web;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

/**
 * 上传扩展名白名单单测（阶段 8 / 文档摄入增强）。
 * 打的是"沉默故障"：白名单若判歪，要么把课件拒之门外（用户可见但难排查），
 * 要么把 .exe/.zip 放进解析链（engine 虽有 magic bytes 兜底，但门口就该说人话拒绝）。
 * 只测纯函数（extOf/isAllowed），不起 Spring 上下文——与 JwtServiceTest 同款轻量纪律。
 */
class DocControllerExtTest {

    @Test
    void allowedFormatsPass() {
        // 产品承诺的五种格式全放行，大小写混写也放行（Windows 用户对大小写无感知）
        for (String name : new String[]{"制度.md", "讲义.txt", "handout.pdf", "第1讲.pptx", "大纲.docx",
                "REPORT.PDF", "Slides.PPTX", "Notes.DocX"}) {
            assertTrue(DocController.isAllowed(name), "应放行: " + name);
        }
    }

    @Test
    void otherFormatsRejected() {
        // Excel/图片/可执行/压缩包一律拒：xlsx 在 engine 也会被拒，但门口先拒话术更清楚
        for (String name : new String[]{"库存.xlsx", "photo.jpg", "game.exe", "pack.zip",
                "无扩展名", "trailing.", ".hidden"}) {
            assertFalse(DocController.isAllowed(name), "应拒绝: " + name);
        }
    }

    @Test
    void doubleExtensionUsesLastSegment() {
        // "讲义.v2.pdf" 这类双后缀按最后一段判——中间缀是文件名的一部分，不是格式
        assertTrue(DocController.isAllowed("讲义.v2.pdf"));
        assertFalse(DocController.isAllowed("恶意.pdf.exe"));
    }
}
