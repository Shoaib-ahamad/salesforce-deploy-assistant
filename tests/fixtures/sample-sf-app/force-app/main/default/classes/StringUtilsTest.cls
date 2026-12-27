@isTest
private class StringUtilsTest {
    @isTest
    static void testSafeTrim() {
        System.assertEquals('', StringUtils.safeTrim(null));
        System.assertEquals('hello', StringUtils.safeTrim('  hello  '));
    }
}
