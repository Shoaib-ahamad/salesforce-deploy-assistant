@isTest
private class AccountServiceTest {
    @isTest
    static void testBulkIndustryUpdate() {
        List<Account> accts = new List<Account>{
            new Account(Name = 'Acme Corp'),
            new Account(Name = 'GlobalTech')
        };
        insert accts;

        Set<Id> ids = new Map<Id, Account>(accts).keySet();
        Test.startTest();
        List<Account> updated = AccountService.updateActiveAccounts(ids, 'Technology');
        Test.stopTest();

        System.assertEquals(2, updated.size());
        System.assertEquals('Technology', updated[0].Industry);
    }
}
