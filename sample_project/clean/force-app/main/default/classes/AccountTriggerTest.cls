@isTest
private class AccountTriggerTest {
    @isTest
    static void testTriggerExecution() {
        Account acc = new Account(Name = 'Trigger Test Inc');
        insert acc;
        acc.Industry = 'Finance';
        update acc;
        System.assertEquals('Finance', [SELECT Industry FROM Account WHERE Id = :acc.Id].Industry);
    }
}
