public with sharing class StringUtils {
    public static String safeTrim(String value) {
        if (value == null) {
            return '';
        }
        return value.trim();
    }
}
